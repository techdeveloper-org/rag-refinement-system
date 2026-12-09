"""PDF parsing for the ingestion pipeline (ADR-4, STORY-008).

Extracts page text and per-block layout features (font name, font size, position)
from a PDF using PyMuPDF (``import fitz``). The block-level font/size/position
features feed the heuristic header detection in ``toc_extractor`` for Scenario B.

The concrete parser is hidden behind the ``Parser`` Protocol so the rest of the
pipeline (TOC, chunking, embedding, upsert) can be exercised with a fake parser
when PyMuPDF is unavailable or when deterministic golden fixtures are required.
No PDF bytes are retained beyond parsing; the caller decides retention.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ingestion.unicode_text import normalize_text

_SPAN_GAP_RATIO = 0.15
"""Horizontal gap (as a fraction of font size) between two spans that implies a
word separator. Kerned intra-word splits stay well below this; inter-word gaps
in 10-12pt body text are typically 0.25-0.5 em."""

logger = logging.getLogger(__name__)

MAX_PDF_BYTES: int = 100 * 1024 * 1024  # 100 MB - fix #246


class ParseError(ValueError):
    """Raised when a PDF cannot be parsed due to content or structural issues."""


@dataclass(frozen=True)
class TextBlock:
    """A single layout block on a page with its dominant typography.

    Attributes:
        text: The block's concatenated text.
        font_size: Dominant font size in points for the block.
        font_name: Dominant font face name for the block.
        x0: Left coordinate of the block bounding box.
        y0: Top coordinate of the block bounding box.
        is_bold: True when the dominant span is bold (heuristic header signal).
    """

    text: str
    font_size: float
    font_name: str
    x0: float
    y0: float
    is_bold: bool = False


@dataclass(frozen=True)
class Page:
    """A parsed page: ordered text blocks plus the flattened page text.

    Attributes:
        number: One-based page number.
        text: Full page text (block order preserved).
        blocks: Layout blocks carrying font/size/position features.
        image_count: Number of embedded raster images on the page; used with the
            text density to decide whether the page is a scan (FR-017).
        height: Page height in points (0.0 when unknown); lets header detection
            reason about vertical position instead of trusting block order alone.
        width: Page width in points (0.0 when unknown); lets header detection put
            side-by-side two-column headings into reading order instead of sorting
            them by their title text.
    """

    number: int
    text: str
    blocks: tuple[TextBlock, ...] = field(default_factory=tuple)
    image_count: int = 0
    height: float = 0.0
    width: float = 0.0


@dataclass(frozen=True)
class ParsedDocument:
    """The structural result of parsing a PDF.

    Attributes:
        page_count: Total number of pages.
        pages: Parsed pages in order.
        native_toc: Native bookmark TOC as ``(level, title, page)`` triples from
            PyMuPDF ``get_toc()``; empty when the PDF has no bookmarks.
        content_hash: Stable SHA-256 of the source bytes for idempotency.
        metadata_title: The document's own title, when it stores one.
        native_toc_is_authoritative: True when ``native_toc`` comes from real
            document structure (Word heading styles) rather than from page
            anchors that can be wrong (PDF bookmarks). An authoritative outline
            is trusted even when several sections share a start page, which is
            the normal shape of a short Word document reconstructed as a single
            page.
    """

    page_count: int
    pages: tuple[Page, ...]
    native_toc: tuple[tuple[int, str, int], ...]
    content_hash: str
    metadata_title: str | None = None
    native_toc_is_authoritative: bool = False


@runtime_checkable
class Parser(Protocol):
    """Parser interface consumed by the pipeline.

    Implementations turn raw PDF bytes into a ``ParsedDocument``. The Protocol
    lets tests inject a deterministic fake without PyMuPDF or real files.
    """

    def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
        """Parse raw PDF bytes into a structural document.

        Args:
            data: Raw PDF file bytes.
            password: Optional user password for password-protected PDFs. When
                the document is encrypted and this is None the parse fails with
                a client-facing hint; when provided, the parser authenticates
                with it and proceeds (never persisted or logged).

        Returns:
            A ParsedDocument with pages, layout blocks, native TOC, and hash.
        """
        ...


def content_hash(data: bytes) -> str:
    """Compute the stable content hash used for idempotent re-upload dedup.

    Args:
        data: Raw document bytes.

    Returns:
        Hex SHA-256 digest of the bytes (OAQ-1 idempotency key).
    """
    return hashlib.sha256(data).hexdigest()


class PyMuPDFParser:
    """PyMuPDF-backed parser extracting text + font/size/position (ADR-4).

    Imports ``fitz`` lazily so the surrounding pipeline and its tests load even
    in environments where PyMuPDF is not installed.
    """

    def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
        """Parse PDF bytes into pages, blocks, and the native bookmark TOC.

        Args:
            data: Raw PDF file bytes.
            password: Optional password for encrypted PDFs; when the document
                needs one and this is None (or wrong) a ParseError is raised.

        Returns:
            A ParsedDocument with per-block typography features and the native
            ``get_toc()`` bookmark list (empty when absent).

        Raises:
            RuntimeError: When PyMuPDF (``fitz``) is not importable.
            ParseError: When the PDF is password-protected without a usable
                password or exceeds MAX_PDF_BYTES.
        """
        try:
            import fitz
        except ImportError as exc:
            raise RuntimeError(
                "PyMuPDF (fitz) is required for PyMuPDFParser; install pymupdf."
            ) from exc

        if len(data) > MAX_PDF_BYTES:
            raise ParseError(
                f"PDF file size ({len(data):,} bytes) exceeds maximum allowed size "
                f"({MAX_PDF_BYTES:,} bytes). Please split the document."
            )

        try:
            doc = fitz.open(stream=data, filetype="pdf")
        except fitz.FileDataError as exc:
            # A structurally invalid PDF (e.g. a %PDF header with no objects) raises
            # here instead of yielding a zero-page document. Left uncaught it escaped
            # as an unhandled 500 and tore the connection down (prodtest finding F3);
            # surface it as the client error it is, on the existing ParseError path.
            raise ParseError(
                "File is not a readable PDF (corrupt, truncated or not PDF at all)"
            ) from exc
        if doc.needs_pass or doc.is_encrypted:
            if password:
                # authenticate() returns >0 on success (the lib versions differ on
                # the exact return convention, so treat any non-zero as granted).
                if doc.authenticate(password):
                    # Authenticated in place: subsequent page access works. The
                    # decrypted bytes are never written anywhere - parsing happens
                    # on the in-memory stream only.
                    return self._parse_document(doc, data)
                doc.close()
                raise ParseError(
                    "The provided password does not decrypt this document. "
                    "Check the password and try again."
                )
            doc.close()
            raise ParseError(
                "Document is password-protected and cannot be parsed. "
                "Provide the document password with the upload (pdf_password) "
                "to ingest it."
            )
        return self._parse_document(doc, data)

    def _parse_document(self, doc: Any, data: bytes) -> ParsedDocument:
        """Parse an already-opened (and, when needed, authenticated) document.

        ``doc`` is an opened ``fitz.Document`` (typed as ``Any`` because fitz is
        imported lazily inside the methods that use it).
        """
        # fitz is already present (``parse`` opened ``doc`` with it); import it
        # here for the FitzError type below.
        import fitz  # noqa: PLC0415 - lazy module import mirrors parse()

        try:
            pages_list: list[Page] = []
            for index in range(doc.page_count):
                try:
                    pages_list.append(self._parse_page(doc, index))
                except (fitz.FitzError, RuntimeError, AttributeError, ValueError, OSError) as exc:
                    logger.warning(
                        "Skipping page %d due to parse error: %s",
                        index,
                        exc,
                    )
            native_toc = tuple(
                (int(level), str(title), int(page))
                for level, title, page in doc.get_toc(simple=True)
            )
            # The PDF metadata title is the document's own name; the upload form
            # title is optional, so this is what the library card shows when the
            # caller did not name the file.
            metadata_title = str(doc.metadata.get("title") or "").strip() or None
            return ParsedDocument(
                page_count=len(pages_list),
                pages=tuple(pages_list),
                native_toc=native_toc,
                content_hash=content_hash(data),
                metadata_title=metadata_title,
            )
        finally:
            doc.close()

    def _parse_page(self, doc: object, index: int) -> Page:
        """Extract one page's blocks with dominant typography per block.

        Args:
            doc: An open ``fitz.Document``.
            index: Zero-based page index.

        Returns:
            A Page with ordered TextBlocks and the flattened page text.
        """
        page = doc[index]  # type: ignore[index]
        layout = page.get_text("dict")
        blocks: list[TextBlock] = []
        page_texts: list[str] = []
        for block in layout.get("blocks", []):
            if "lines" not in block:
                continue
            parsed = self._parse_block(block)
            if parsed is None:
                continue
            blocks.append(parsed)
            page_texts.append(parsed.text)
        try:
            image_count = len(page.get_images(full=True))
        except Exception:  # noqa: BLE001 - image listing is advisory only
            image_count = 0
        try:
            page_height = float(page.rect.height)
        except Exception:  # noqa: BLE001 - geometry is advisory only
            page_height = 0.0
        try:
            page_width = float(page.rect.width)
        except Exception:  # noqa: BLE001 - geometry is advisory only
            page_width = 0.0
        return Page(
            number=index + 1,
            text="\n".join(page_texts),
            blocks=tuple(blocks),
            image_count=image_count,
            height=page_height,
            width=page_width,
        )

    @staticmethod
    def _parse_block(block: dict) -> TextBlock | None:
        """Reduce a PyMuPDF dict block to a single TextBlock or ``None``.

        Picks the dominant span typography (largest span text wins) so heuristic
        header detection sees a representative font size / face per block.

        Args:
            block: A PyMuPDF ``get_text('dict')`` block.

        Returns:
            A TextBlock, or None when the block holds no text.
        """
        lines = block.get("lines", []) or []
        all_spans = [span for line in lines for span in line.get("spans", [])]
        line_texts = [_join_spans(line.get("spans", []) or []) for line in lines]
        text = "\n".join(part for part in line_texts if part).strip()
        if not text:
            return None
        dominant = max(all_spans, key=lambda span: len(span.get("text", "")), default=None)
        if dominant is None:  # pragma: no cover - defensive: unreachable once text is non-empty
            return None
        font_name = str(dominant.get("font", ""))
        bbox = block.get("bbox", (0.0, 0.0, 0.0, 0.0))
        return TextBlock(
            text=text,
            font_size=float(dominant.get("size", 0.0)),
            font_name=font_name,
            x0=float(bbox[0]),
            y0=float(bbox[1]),
            is_bold="bold" in font_name.lower() or bool(int(dominant.get("flags", 0)) & 16),
        )

def _join_spans(spans: list[dict]) -> str:
    """Join a line's spans, inserting a space where the layout shows a gap.

    PDFs frequently split a line into adjacent spans (font changes, kerned
    runs, copy-protection artefacts) whose text carries no separating space;
    concatenating them raw glues words together ("is listed" becomes
    "islisted"), which then corrupts TOC titles, chunk text and answers.
    A horizontal gap between consecutive spans wider than a fraction of the
    font size is the layout's own word separator, so re-insert it.

    Args:
        spans: One line's spans from ``get_text('dict')``.

    Returns:
        The span texts joined with layout-implied spaces.
    """
    parts: list[str] = []
    previous: dict | None = None
    for span in spans:
        text = normalize_text(str(span.get("text", "")))
        if not text:
            continue
        if previous is not None:
            try:
                gap = float(span["bbox"][0]) - float(previous["bbox"][2])
            except (KeyError, TypeError, IndexError, ValueError):
                gap = 0.0
            size = max(float(previous.get("size", 0.0) or 0.0), 1.0)
            if (
                gap > size * _SPAN_GAP_RATIO
                and not previous["text"].endswith((" ", "\n", "\t"))
                and not text.startswith((" ", "\t"))
            ):
                parts.append(" ")
        parts.append(text)
        previous = span
    return "".join(parts)
