"""Tests for Word (.docx / .doc) ingestion support.

The pipeline was written around ``ParsedDocument``; these tests pin that a Word
document maps onto the same shape faithfully enough that every downstream stage
(TOC, chunking, Q&A dataset, quiz) works unchanged:

* format sniffing decides from bytes, never from the filename,
* Word's own outline structure becomes the native TOC (Scenario A),
* headings, body paragraphs and table rows all reach the block flow in reading
  order with usable typography signals,
* long documents page sensibly in reading order,
* a legacy .doc is either converted (converter present) or rejected with an
  actionable message - never silently ingested as garbage.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from ingestion.docx_parser import (
    DOCX_FORMAT,
    LEGACY_DOC_FORMAT,
    LEGACY_DOC_NEEDS_CONVERTER_DETAIL,
    PDF_FORMAT,
    UNKNOWN_FORMAT,
    DocxParser,
    MultiFormatParser,
    convert_legacy_doc,
    legacy_doc_converter_available,
    sniff_format,
)
from ingestion.parser import Page, ParsedDocument, ParseError


def build_docx(
    *,
    title: str | None = None,
    headings: list[tuple[int, str]] | None = None,
    body: list[str] | None = None,
    table: list[list[str]] | None = None,
) -> bytes:
    """Build a small in-memory DOCX for the parser tests.

    Args:
        title: Core-properties title (omitted when None).
        headings: ``(level, text)`` heading paragraphs in order.
        body: Plain body paragraphs appended after the headings.
        table: Optional table rendered as rows of cells.

    Returns:
        The DOCX bytes.
    """
    docx = pytest.importorskip("docx")
    document = docx.Document()
    if title:
        document.core_properties.title = title
    for level, text in headings or []:
        document.add_heading(text, level=level)
    for text in body or []:
        document.add_paragraph(text)
    if table:
        rows = len(table)
        cols = max(len(row) for row in table)
        built = document.add_table(rows=rows, cols=cols)
        for row_index, row in enumerate(table):
            for col_index, cell in enumerate(row):
                built.cell(row_index, col_index).text = cell
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_sniff_detects_each_supported_format() -> None:
    """Magic bytes, not the filename, decide the format."""
    assert sniff_format(b"%PDF-1.7\n...") == PDF_FORMAT
    assert sniff_format(build_docx(body=["hello"])) == DOCX_FORMAT
    assert sniff_format(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy") == LEGACY_DOC_FORMAT
    assert sniff_format(b"hello world") == UNKNOWN_FORMAT
    assert sniff_format(b"") == UNKNOWN_FORMAT


def test_sniff_rejects_a_zip_that_is_not_a_word_document() -> None:
    """A plain ZIP (an .xlsx, for example) is not mistaken for a DOCX."""
    import zipfile

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    assert sniff_format(buffer.getvalue()) == UNKNOWN_FORMAT


def test_docx_headings_become_the_native_toc() -> None:
    """Heading styles drive the outline, so the pipeline takes Scenario A."""
    data = build_docx(
        headings=[(1, "1. Introduction"), (2, "1.1 Scope"), (1, "2. Leave Policy")],
        body=["Welcome to Acme.", "This handbook covers everything."],
    )
    parsed = DocxParser().parse(data)

    assert parsed.page_count == 1
    assert parsed.native_toc == (
        (1, "1. Introduction", 1),
        (2, "1.1 Scope", 1),
        (1, "2. Leave Policy", 1),
    )
    assert parsed.content_hash
    assert "Welcome to Acme." in parsed.pages[0].text


def test_docx_blocks_carry_typography_for_heuristic_fallback() -> None:
    """A heading block is larger and bolder than the body text around it."""
    data = build_docx(headings=[(1, "Introduction")], body=["Body text."])
    blocks = DocxParser().parse(data).pages[0].blocks

    heading, body = blocks[0], blocks[1]
    assert heading.is_bold is True
    assert body.is_bold is False
    assert heading.font_size > body.font_size
    assert heading.y0 < body.y0  # reading order is encoded in the offset


def test_docx_without_headings_has_no_native_toc() -> None:
    """No outline in the file means the pipeline falls back to typography."""
    parsed = DocxParser().parse(build_docx(body=["Just a paragraph.", "And another."]))
    assert parsed.native_toc == ()
    assert parsed.pages[0].blocks  # blocks still present for Scenario B


def test_docx_table_rows_reach_the_block_flow() -> None:
    """Table content is ingested, one block per row, cells kept in order."""
    data = build_docx(
        headings=[(1, "Fee schedule")],
        table=[["Category", "Limit"], ["Meals", "50 USD per day"]],
    )
    text = DocxParser().parse(data).pages[0].text
    assert "Meals | 50 USD per day" in text


def test_docx_metadata_title_is_read() -> None:
    """The document's own title is used when the upload carries none."""
    parsed = DocxParser().parse(build_docx(title="Acme Employee Handbook", body=["x"]))
    assert parsed.metadata_title == "Acme Employee Handbook"


def test_docx_paginates_long_documents_in_reading_order() -> None:
    """A long document is split into several reconstructed pages."""
    body = [f"Paragraph {index}: " + ("lorem ipsum " * 20) for index in range(60)]
    parsed = DocxParser().parse(build_docx(body=body))

    assert parsed.page_count > 1
    numbers = [page.number for page in parsed.pages]
    assert numbers == list(range(1, parsed.page_count + 1))
    joined = "\n".join(page.text for page in parsed.pages)
    # No paragraph lost or duplicated by the pagination.
    assert joined.count("Paragraph 0:") == 1
    assert joined.count("Paragraph 59:") == 1


def test_docx_heading_page_numbers_follow_pagination() -> None:
    """A heading in the second half of a long document points at its page."""
    body = [f"Paragraph {index}: " + ("lorem ipsum " * 20) for index in range(40)]
    data = build_docx(headings=[(1, "Introduction")], body=body)
    docx = pytest.importorskip("docx")
    document = docx.Document(io.BytesIO(data))
    document.add_heading("Deep Section", level=1)
    document.add_paragraph("Trailing text.")
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = DocxParser().parse(buffer.getvalue())
    depths = dict((title, page) for _level, title, page in parsed.native_toc)
    assert depths["Introduction"] == 1
    assert depths["Deep Section"] > 1


def test_docx_without_text_is_rejected() -> None:
    """An image-only Word document fails with the client-facing message."""
    with pytest.raises(ParseError, match="no readable text"):
        DocxParser().parse(build_docx())


def test_docx_that_is_not_a_word_document_is_rejected() -> None:
    """A corrupt ZIP fails as an unreadable Word document, not a 500."""
    with pytest.raises(ParseError, match="not a readable Word"):
        DocxParser().parse(b"PK\x03\x04" + b"garbage" * 10)


def test_docx_title_is_trimmed_to_a_toc_title() -> None:
    """Long headings are capped so a TOC entry stays readable."""
    long_heading = "A very long heading " + ("that keeps going " * 20)
    parsed = DocxParser().parse(build_docx(headings=[(1, long_heading)], body=["x"]))
    title = parsed.native_toc[0][1]
    assert len(title) <= 200
    assert title.endswith("…")


def test_multi_format_parser_dispatches_pdf_to_the_pdf_parser() -> None:
    """PDF bytes keep going through the PyMuPDF path (password included)."""

    class RecordingPdfParser:
        def __init__(self) -> None:
            self.calls: list[str | None] = []

        def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
            self.calls.append(password)
            return ParsedDocument(
                page_count=1,
                pages=(Page(number=1, text="pdf text"),),
                native_toc=(),
                content_hash="hash",
            )

    recorder = RecordingPdfParser()
    parser = MultiFormatParser(pdf_parser=recorder)
    result = parser.parse(b"%PDF-1.7 secret", "open-sesame")

    assert result.page_count == 1
    assert recorder.calls == ["open-sesame"]


def test_multi_format_parser_dispatches_docx_to_the_word_parser() -> None:
    """DOCX bytes are parsed by the Word path."""
    parsed = MultiFormatParser().parse(build_docx(headings=[(1, "Intro")], body=["body"]))
    assert parsed.native_toc == ((1, "Intro", 1),)


def test_multi_format_parser_rejects_unknown_payloads() -> None:
    """Unrecognised bytes are a client error with the accepted formats listed."""
    with pytest.raises(ParseError, match="Only PDF and Word documents"):
        MultiFormatParser().parse(b"not a document at all")


def test_legacy_doc_conversion_reports_a_missing_converter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without LibreOffice a .doc upload fails with an actionable message."""
    monkeypatch.setattr("ingestion.docx_parser.shutil.which", lambda _name: None)
    assert legacy_doc_converter_available() is False
    with pytest.raises(ParseError) as excinfo:
        convert_legacy_doc(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy")
    assert str(excinfo.value) == LEGACY_DOC_NEEDS_CONVERTER_DETAIL


def test_multi_format_parser_converts_legacy_doc_when_a_converter_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A .doc is converted to DOCX first, then parsed like any Word document."""
    converted = build_docx(headings=[(1, "Converted Section")], body=["converted body"])
    # Both the availability check and the conversion are patched: with a converter
    # present the pipeline prefers it (it preserves the original formatting),
    # otherwise the text is decoded from the piece table directly.
    monkeypatch.setattr("ingestion.docx_parser._converter_executable", lambda: "soffice")
    monkeypatch.setattr("ingestion.docx_parser.convert_legacy_doc", lambda data: converted)

    parsed = MultiFormatParser().parse(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1legacy")
    assert parsed.native_toc == ((1, "Converted Section", 1),)
    assert "converted body" in parsed.pages[0].text


def test_docx_title_style_is_treated_as_a_top_level_heading() -> None:
    """Word's ``Title`` style starts the outline at level 1, ``Subtitle`` at 2."""
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.add_paragraph("Handbook", style="Title")
    document.add_paragraph("Employee edition", style="Subtitle")
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = DocxParser().parse(buffer.getvalue())
    assert parsed.native_toc == ((1, "Handbook", 1), (2, "Employee edition", 1))


def test_docx_custom_style_inheriting_a_heading_is_a_heading() -> None:
    """A custom style based on ``Heading 2`` still produces a level-2 section."""
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.styles.add_style("Policy Section", 1).base_style = document.styles["Heading 2"]
    document.add_paragraph("Travel Policy", style="Policy Section")
    document.add_paragraph("Body.")
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = DocxParser().parse(buffer.getvalue())
    assert parsed.native_toc == ((2, "Travel Policy", 1),)


def test_docx_explicit_outline_level_is_honoured() -> None:
    """An explicit ``w:outlineLvl`` wins even when the style is body text.

    This is what Word actually writes for a paragraph whose outline level was
    set by hand, so the parser must read the stored XML rather than only
    inspecting style names.
    """
    docx = pytest.importorskip("docx")
    from docx.oxml.ns import qn

    document = docx.Document()
    paragraph = document.add_paragraph("Silent Section")
    level_element = paragraph._p.get_or_add_pPr().makeelement(qn("w:outlineLvl"), {})
    level_element.set(qn("w:val"), "1")  # 0-based in Word: Heading 2
    paragraph._p.get_or_add_pPr().append(level_element)
    document.add_paragraph("Body.")
    buffer = io.BytesIO()
    document.save(buffer)

    parsed = DocxParser().parse(buffer.getvalue())
    assert parsed.native_toc == ((2, "Silent Section", 1),)


def test_docx_run_and_style_typography_are_used_as_evidence() -> None:
    """Explicit run size, run bold and left indent reach the layout block."""
    docx = pytest.importorskip("docx")
    from docx.shared import Pt

    document = docx.Document()
    paragraph = document.add_paragraph()
    run = paragraph.add_run("Custom styled line")
    run.font.size = Pt(17)
    run.bold = True
    paragraph.paragraph_format.left_indent = Pt(24)
    buffer = io.BytesIO()
    document.save(buffer)

    block = DocxParser().parse(buffer.getvalue()).pages[0].blocks[0]
    assert block.font_size == pytest.approx(17.0)
    assert block.is_bold is True
    assert block.x0 == pytest.approx(24.0, abs=0.5)


def test_converter_writes_a_docx_and_returns_its_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The legacy .doc path shells out to the converter and reads its output."""
    converted = build_docx(headings=[(1, "Converted")], body=["body"])
    monkeypatch.setattr("ingestion.docx_parser._converter_executable", lambda: "soffice")
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):  # noqa: ANN001, ANN003 - mirrors subprocess.run
        calls.append(list(argv))
        outdir = argv[argv.index("--outdir") + 1]
        (Path(outdir) / "upload.docx").write_bytes(converted)

        class _Done:
            returncode = 0

        return _Done()

    monkeypatch.setattr("ingestion.docx_parser.subprocess.run", fake_run)
    assert convert_legacy_doc(b"\xd0\xcf\x11\xe0legacy") == converted
    assert calls and calls[0][0] == "soffice"
    assert "--headless" in calls[0]


def test_converter_without_output_reports_an_actionable_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A converter that produced nothing is reported, not silently ingested."""
    monkeypatch.setattr("ingestion.docx_parser._converter_executable", lambda: "soffice")
    monkeypatch.setattr("ingestion.docx_parser.subprocess.run", lambda *a, **k: None)

    with pytest.raises(ParseError, match="could not be converted"):
        convert_legacy_doc(b"\xd0\xcf\x11\xe0legacy")


def test_converter_process_failure_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """An OSError from the converter becomes a ParseError, never a 500."""
    monkeypatch.setattr("ingestion.docx_parser._converter_executable", lambda: "soffice")

    def boom(*_args, **_kwargs):
        raise OSError("converter exploded")

    monkeypatch.setattr("ingestion.docx_parser.subprocess.run", boom)

    with pytest.raises(ParseError, match="could not be converted"):
        convert_legacy_doc(b"\xd0\xcf\x11\xe0legacy")


def test_multi_format_parser_exposes_the_pdf_parser() -> None:
    """The dispatcher keeps the injected PDF parser reachable (introspection)."""
    parser = MultiFormatParser()
    assert parser.pdf_parser is not None
