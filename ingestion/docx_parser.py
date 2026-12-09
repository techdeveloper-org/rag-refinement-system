"""Word (.docx / .doc) support for the ingestion pipeline.

The pipeline was built around ``ParsedDocument`` (pages, layout blocks, native
TOC, content hash). Word documents have no fixed pages, so this module maps a
DOCX onto that same shape instead of teaching every downstream stage about a
second format:

* **Pages** are reconstructed in reading order from the document body by
  filling a character budget (roughly one printed page of body text per
  pseudo-page, never splitting a paragraph). Page numbers in citations are
  therefore *reading-order pages*, which is what a Word reader has: Word
  itself paginates at render time and the file stores no page breaks.
* **Blocks** carry the typography signals the heuristic TOC extractor already
  understands: heading paragraphs get a large font size and ``is_bold``, body
  paragraphs get their style/run size, and the vertical offset is simulated so
  header detection can keep reasoning about position.
* **Native TOC** is read straight from Word's own outline structure (``Heading
  N`` styles, ``outline_level``, and styles derived from them), which is far
  more reliable than guessing from typography - so a well-formed DOCX takes the
  Scenario-A path with exact section titles.
* **``.doc``** (legacy OLE2 binary) needs a converter; when LibreOffice is on
  PATH the file is converted to DOCX in a temp directory and parsed the same
  way, otherwise the upload is rejected with an actionable message instead of
  being silently ingested as garbage.

Parsing is done fully in memory: no document bytes are written anywhere except
the throwaway temp file a legacy conversion needs.
"""

from __future__ import annotations

import io
import logging
import re
import shutil

# Only the optional legacy .doc converter is ever spawned (absolute binary,
# fixed argv, no shell); every other format is parsed in-process.
import subprocess  # noqa: S404  # nosec B404
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from ingestion.parser import (
    Page,
    ParsedDocument,
    ParseError,
    Parser,
    PyMuPDFParser,
    TextBlock,
    content_hash,
)
from ingestion.unicode_text import normalize_text

logger = logging.getLogger(__name__)

DOCX_FORMAT: Final = "docx"
LEGACY_DOC_FORMAT: Final = "doc"
PDF_FORMAT: Final = "pdf"
UNKNOWN_FORMAT: Final = "unknown"

DocumentFormat = Literal["pdf", "docx", "doc", "unknown"]

DOCX_MEDIA_TYPE: Final = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)
LEGACY_DOC_MEDIA_TYPE: Final = "application/msword"

UNSUPPORTED_UPLOAD_DETAIL: Final = (
    "Only PDF and Word documents are accepted (application/pdf, "
    f"{DOCX_MEDIA_TYPE} or {LEGACY_DOC_MEDIA_TYPE})."
)
LEGACY_DOC_NEEDS_CONVERTER_DETAIL: Final = (
    "Legacy .doc files need a converter that is not installed on this server. "
    "Open the file in Word or LibreOffice and save it as .docx or PDF, then upload it again."
)
LEGACY_DOC_NEEDS_CONVERTER_CODE: Final = "LEGACY_DOC_CONVERTER_MISSING"

_MAX_HEADING_LEVEL: Final = 6
_PAGE_CHAR_BUDGET: Final = 2400
"""Characters of body text per reconstructed page (about one printed page)."""

_LINE_HEIGHT_PT: Final = 14.0
_CHARS_PER_LINE: Final = 90
_PAGE_HEIGHT_PT: Final = 792.0

_OLE2_MAGIC: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGIC: Final = b"PK\x03\x04"
_PDF_MAGIC: Final = b"%PDF-"

_HEADING_NAME_RE = re.compile(r"(?:heading|titre|t[ií]tulo|überschrift)\s*_?(\d+)", re.I)


def sniff_format(data: bytes) -> DocumentFormat:
    """Identify an upload by its magic bytes, not by its filename.

    Trusting ``Content-Type`` or the extension lets a renamed file slip past the
    format gate and fail deep inside the pipeline; sniffing the bytes lets the
    API reject the wrong thing at the boundary and pick the right parser for the
    right thing.

    Args:
        data: The raw uploaded bytes (at least the first few bytes are read).

    Returns:
        ``"pdf"``, ``"docx"`` (a ZIP container holding ``word/document.xml``),
        ``"doc"`` (legacy OLE2 compound file), or ``"unknown"``.
    """
    if data.startswith(_PDF_MAGIC):
        return PDF_FORMAT
    if data.startswith(_ZIP_MAGIC):
        # A DOCX is a ZIP whose [Content_Types].xml declares the Word part. Any
        # other ZIP (xlsx, pptx, epub) is not ingestible here.
        if b"word/document.xml" in data[:16384] or _zip_has_word_part(data):
            return DOCX_FORMAT
        return UNKNOWN_FORMAT
    if data.startswith(_OLE2_MAGIC):
        return LEGACY_DOC_FORMAT
    return UNKNOWN_FORMAT


def _zip_has_word_part(data: bytes) -> bool:
    """Return whether a ZIP payload contains the DOCX main document part.

    The central directory (where file names live when the local header is
    compressed/streamed) is searched too, so a DOCX whose ``[Content_Types].xml``
    sits past the first few KiB is still recognised.

    Args:
        data: Raw ZIP bytes.

    Returns:
        True when a ``word/document.xml`` entry name appears in the payload.
    """
    try:
        with io.BytesIO(data) as buffer:
            import zipfile  # noqa: PLC0415 - stdlib import kept local to the sniff path

            with zipfile.ZipFile(buffer) as archive:
                return "word/document.xml" in archive.namelist()
    except Exception:  # noqa: BLE001 - a broken ZIP is simply "not a docx"
        return False


def legacy_doc_converter_available() -> bool:
    """Return whether a legacy ``.doc`` → ``.docx`` converter is installed.

    LibreOffice (``soffice`` / ``libreoffice``) is the only converter used: it is
    already present wherever these files are authored. When it is absent the API
    rejects ``.doc`` uploads with an actionable message instead of pretending.
    """
    return _converter_executable() is not None


def _converter_executable() -> str | None:
    """Locate the LibreOffice executable, if any.

    Returns:
        The absolute path to ``soffice``/``libreoffice``, or None.
    """
    return shutil.which("soffice") or shutil.which("libreoffice")


def convert_legacy_doc(data: bytes, *, timeout_seconds: int = 120) -> bytes:
    """Convert legacy ``.doc`` bytes to ``.docx`` bytes via LibreOffice.

    Args:
        data: Raw legacy Word bytes.
        timeout_seconds: Hard limit for the converter process.

    Returns:
        The converted DOCX bytes.

    Raises:
        ParseError: When no converter is installed or the conversion fails.
    """
    executable = _converter_executable()
    if executable is None:
        raise ParseError(LEGACY_DOC_NEEDS_CONVERTER_DETAIL)
    with tempfile.TemporaryDirectory(prefix="rag-doc-") as tmpdir:
        source = Path(tmpdir) / "upload.doc"
        source.write_bytes(data)
        try:
            subprocess.run(  # noqa: S603  # nosec B603
                [
                    executable,
                    "--headless",
                    "--norestore",
                    "--convert-to",
                    "docx",
                    "--outdir",
                    tmpdir,
                    str(source),
                ],
                capture_output=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ParseError(
                "The legacy .doc file could not be converted. Save it as .docx or PDF "
                "and upload it again."
            ) from exc
        converted = Path(tmpdir) / "upload.docx"
        if not converted.is_file():
            raise ParseError(
                "The legacy .doc file could not be converted (it may be corrupt or "
                "password-protected). Save it as .docx or PDF and upload it again."
            )
        return converted.read_bytes()


@dataclass(frozen=True)
class _FlowItem:
    """One body element in reading order with its typography signals."""

    text: str
    heading_level: int | None
    font_size: float
    is_bold: bool
    indent_pt: float


class DocxParser:
    """Parse ``.docx`` bytes into the same ``ParsedDocument`` shape as a PDF.

    Sections come from Word's outline structure (heading styles), pages are
    reconstructed in reading order, and blocks carry the font size/bold flags the
    heuristic TOC extractor uses as a fallback for documents without headings.
    """

    def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
        """Parse DOCX bytes into pages, blocks and the outline TOC.

        Args:
            data: Raw ``.docx`` bytes.
            password: Accepted for interface parity; Word documents carry their
                own protection inside the file and are not opened here.

        Returns:
            A ParsedDocument with reconstructed pages and the heading outline.

        Raises:
            RuntimeError: When python-docx is not installed.
            ParseError: When the payload is not a readable Word document or
                holds no text at all.
        """
        try:
            import docx
        except ImportError as exc:  # pragma: no cover - dependency is pinned
            raise RuntimeError(
                "python-docx is required for DocxParser; install python-docx."
            ) from exc

        try:
            document = docx.Document(io.BytesIO(data))
        except Exception as exc:  # noqa: BLE001 - python-docx raises many types
            raise ParseError(
                "File is not a readable Word (.docx) document "
                "(corrupt, truncated or a legacy .doc renamed to .docx)."
            ) from exc

        items = [item for item in self._flow_items(document) if item.text]
        if not items:
            raise ParseError(
                "The Word document contains no readable text (it may hold only "
                "images or empty placeholders)."
            )

        pages, heading_pages = self._paginate(items)
        native_toc = tuple(
            (level, title, page_number)
            for level, title, page_number in heading_pages
            if title
        )
        metadata_title = self._metadata_title(document)
        return ParsedDocument(
            page_count=len(pages),
            pages=tuple(pages),
            native_toc=native_toc,
            content_hash=content_hash(data),
            metadata_title=metadata_title,
            # Word's heading styles are the document's real outline, so it is
            # trusted even when every heading lands on one reconstructed page
            # (a short document), unlike a PDF's bookmark page anchors.
            native_toc_is_authoritative=True,
        )

    @staticmethod
    def _metadata_title(document: Any) -> str | None:
        """Read the document's own title from its core properties.

        Args:
            document: An opened ``docx.Document``.

        Returns:
            The trimmed title, or None when the file carries none.
        """
        try:
            title = str(document.core_properties.title or "").strip()
        except Exception:  # noqa: BLE001 - metadata is advisory only
            return None
        return title or None

    def _flow_items(self, document: Any) -> list[_FlowItem]:
        """Flatten the document body (paragraphs and tables) in reading order.

        Args:
            document: An opened ``docx.Document``.

        Returns:
            One ``_FlowItem`` per non-empty paragraph and per table row.
        """
        from docx.table import Table  # noqa: PLC0415 - optional dependency
        from docx.text.paragraph import Paragraph  # noqa: PLC0415

        items: list[_FlowItem] = []
        for element in document.element.body.iterchildren():
            tag = element.tag.rsplit("}", 1)[-1]
            if tag == "p":
                item = self._paragraph_item(Paragraph(element, document))
                if item is not None:
                    items.append(item)
            elif tag == "tbl":
                items.extend(self._table_items(Table(element, document)))
        return items

    def _paragraph_item(self, paragraph: Any) -> _FlowItem | None:
        """Reduce one paragraph to a flow item (or None when it holds no text).

        Args:
            paragraph: A ``docx`` Paragraph.

        Returns:
            The flow item, or None for an empty paragraph.
        """
        text = normalize_text(paragraph.text or "").strip()
        if not text:
            return None
        level = _heading_level(paragraph)
        font_size = _font_size(paragraph, level)
        is_bold = level is not None or _is_bold(paragraph)
        return _FlowItem(
            text=text,
            heading_level=level,
            font_size=font_size,
            is_bold=is_bold,
            indent_pt=_indent_pt(paragraph),
        )

    def _table_items(self, table: Any) -> list[_FlowItem]:
        """Flatten a table into one flow item per row.

        Word tables carry real content (policy tables, fee schedules), so they
        must reach the chunker; a row becomes a single item with its cells joined
        by ``" | "`` to keep the row readable for retrieval.

        Args:
            table: A ``docx`` Table.

        Returns:
            One flow item per non-empty row.
        """
        items: list[_FlowItem] = []
        for row in table.rows:
            cells = []
            for cell in row.cells:
                cell_text = " ".join(
                    (paragraph.text or "").strip() for paragraph in cell.paragraphs
                ).strip()
                if cell_text:
                    cells.append(normalize_text(cell_text))
            if not cells:
                continue
            items.append(
                _FlowItem(
                    text=" | ".join(cells),
                    heading_level=None,
                    font_size=11.0,
                    is_bold=False,
                    indent_pt=0.0,
                )
            )
        return items

    def _paginate(
        self, items: list[_FlowItem]
    ) -> tuple[list[Page], list[tuple[int, str, int]]]:
        """Fill reconstructed pages in reading order and record heading pages.

        Args:
            items: Body items in reading order.

        Returns:
            The reconstructed pages plus ``(level, title, page)`` triples for
            every heading, in document order.
        """
        pages: list[Page] = []
        headings: list[tuple[int, str, int]] = []
        blocks: list[TextBlock] = []
        page_lines: list[str] = []
        consumed = 0
        y_offset = 0.0

        def flush() -> None:
            nonlocal blocks, page_lines, consumed, y_offset
            if not page_lines and not blocks:
                return
            pages.append(
                Page(
                    number=len(pages) + 1,
                    text="\n".join(page_lines),
                    blocks=tuple(blocks),
                    image_count=0,
                    height=_PAGE_HEIGHT_PT,
                    width=612.0,
                )
            )
            blocks = []
            page_lines = []
            consumed = 0
            y_offset = 0.0

        for item in items:
            estimated_lines = max(1, -(-len(item.text) // _CHARS_PER_LINE))
            if consumed and consumed + len(item.text) > _PAGE_CHAR_BUDGET:
                flush()
            blocks.append(
                TextBlock(
                    text=item.text,
                    font_size=item.font_size,
                    font_name="Bold" if item.is_bold else "Regular",
                    x0=item.indent_pt,
                    y0=y_offset,
                    is_bold=item.is_bold,
                )
            )
            page_lines.append(item.text)
            consumed += len(item.text)
            y_offset += estimated_lines * _LINE_HEIGHT_PT
            if item.heading_level is not None:
                headings.append(
                    (
                        item.heading_level,
                        _toc_title(item.text),
                        len(pages) + 1,
                    )
                )
        flush()
        return pages, headings


def _toc_title(text: str, limit: int = 200) -> str:
    """Trim a heading paragraph to a usable TOC title.

    Args:
        text: The heading's full text.
        limit: Maximum title length.

    Returns:
        The collapsed, length-capped title without a trailing colon or period.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) > limit:
        collapsed = collapsed[: limit - 1].rstrip() + "…"
    return collapsed.rstrip(":.")


def _heading_level(paragraph: Any) -> int | None:
    """Resolve a paragraph's outline level (1-6) from Word's own structure.

    Word stores the outline in three different places depending on how the
    document was authored: the style name (``Heading 2``), the style id
    (``Heading2``), an inherited base style, or an explicit
    ``w:outlineLvl`` on the paragraph. All of them are checked so a document
    built with a custom style based on ``Heading 1`` still yields sections.

    Args:
        paragraph: A ``docx`` Paragraph.

    Returns:
        The 1-based heading level, or None for body text.
    """
    try:
        outline = paragraph.paragraph_format.outline_level
    except Exception:  # noqa: BLE001 - not every python-docx version exposes it
        outline = None
    if not isinstance(outline, int):
        outline = _outline_level_from_xml(paragraph)
    if isinstance(outline, int) and 0 <= outline < _MAX_HEADING_LEVEL:
        return outline + 1

    style: Any = getattr(paragraph, "style", None)
    for _ in range(5):  # walk the style inheritance chain
        if style is None:
            break
        name = str(getattr(style, "name", "") or "")
        style_id = str(getattr(style, "style_id", "") or "")
        for candidate in (name, style_id):
            match = _HEADING_NAME_RE.search(candidate)
            if match:
                level = int(match.group(1))
                if 1 <= level <= _MAX_HEADING_LEVEL:
                    return level
        if name.strip().lower() in {"title", "subtitle"}:
            return 1 if name.strip().lower() == "title" else 2
        style = getattr(style, "base_style", None)
    return None


def _outline_level_from_xml(paragraph: Any) -> int | None:
    """Read Word's explicit ``w:outlineLvl`` from the paragraph (0-based).

    python-docx does not expose the outline level, but Word writes it on every
    paragraph whose outline was set by hand or by a heading style, so reading the
    stored XML covers both. The paragraph's own value wins over its style's.

    Args:
        paragraph: A ``docx`` Paragraph.

    Returns:
        The 0-based outline level, or None when the document stores none.
    """
    try:
        from docx.oxml.ns import qn  # noqa: PLC0415 - optional dependency
    except ImportError:  # pragma: no cover - python-docx is pinned
        return None

    def _value_from(element: Any) -> int | None:
        if element is None:
            return None
        properties = getattr(element, "pPr", None)
        if properties is None:
            return None
        level_element = properties.find(qn("w:outlineLvl"))
        if level_element is None:
            return None
        raw = level_element.get(qn("w:val"))
        try:
            return int(raw) if raw is not None else None
        except ValueError:
            return None

    own = _value_from(getattr(paragraph, "_p", None))
    if own is not None:
        return own
    style_element = getattr(getattr(paragraph, "style", None), "element", None)
    return _value_from(style_element)


def _font_size(paragraph: Any, level: int | None) -> float:
    """Estimate the paragraph's font size in points.

    Args:
        paragraph: A ``docx`` Paragraph.
        level: The resolved heading level, when the paragraph is a heading.

    Returns:
        The size in points: the explicit run/style size when stored, otherwise a
        size implied by the heading level (so headers stay visually larger than
        body text for the heuristic extractor).
    """
    for run in list(getattr(paragraph, "runs", []) or [])[:3]:
        size = getattr(run.font, "size", None)
        if size is not None:
            try:
                return float(size.pt)
            except (AttributeError, TypeError, ValueError):
                continue
    try:
        style_size = paragraph.style.font.size
        if style_size is not None:
            return float(style_size.pt)
    except Exception:  # noqa: BLE001 - advisory attribute
        logger.debug("font size unavailable from the paragraph style", exc_info=True)
    if level is not None:
        return float(max(26 - 2 * level, 13))
    return 11.0


def _is_bold(paragraph: Any) -> bool:
    """Return whether any of the paragraph's first runs is bold.

    Args:
        paragraph: A ``docx`` Paragraph.

    Returns:
        True when a run (or the paragraph style) is explicitly bold.
    """
    for run in list(getattr(paragraph, "runs", []) or [])[:3]:
        if run.bold:
            return True
    try:
        return bool(paragraph.style.font.bold)
    except Exception:  # noqa: BLE001 - advisory attribute
        return False


def _indent_pt(paragraph: Any) -> float:
    """Return the paragraph's left indent in points (0.0 when unstyled).

    Args:
        paragraph: A ``docx`` Paragraph.

    Returns:
        The left indent in points.
    """
    try:
        indent = paragraph.paragraph_format.left_indent
        if indent is None:
            return 0.0
        return float(indent.pt)
    except Exception:  # noqa: BLE001 - advisory attribute
        return 0.0


class MultiFormatParser:
    """Dispatch an upload to the parser for its sniffed format.

    The pipeline injects a single ``Parser``; this keeps that contract while
    letting PDF and Word documents travel the same path. PDF bytes are handed to
    the PyMuPDF parser unchanged (encrypted-PDF handling included); DOCX bytes go
    to :class:`DocxParser`; legacy ``.doc`` bytes are converted first.

    Attributes:
        pdf_parser: The parser used for PDF payloads.
    """

    def __init__(self, pdf_parser: Parser | None = None) -> None:
        """Create the dispatcher.

        Args:
            pdf_parser: Parser for PDF payloads (defaults to ``PyMuPDFParser``).
        """
        self._pdf_parser: Parser = pdf_parser or PyMuPDFParser()
        self._docx_parser = DocxParser()

    @property
    def pdf_parser(self) -> Parser:
        """The parser this dispatcher uses for PDF payloads."""
        return self._pdf_parser

    def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
        """Parse bytes of any supported format into a ``ParsedDocument``.

        Args:
            data: Raw uploaded bytes.
            password: Optional password for encrypted PDFs; ignored for Word.

        Returns:
            The parsed document.

        Raises:
            ParseError: When the payload's format is unsupported, unreadable, or
                (for legacy ``.doc``) not convertible on this server.
        """
        detected = sniff_format(data)
        if detected == PDF_FORMAT:
            return self._pdf_parser.parse(data, password)
        if detected == DOCX_FORMAT:
            return self._docx_parser.parse(data)
        if detected == LEGACY_DOC_FORMAT:
            logger.info("Converting a legacy .doc upload before parsing")
            return self._docx_parser.parse(convert_legacy_doc(data))
        raise ParseError(UNSUPPORTED_UPLOAD_DETAIL)
