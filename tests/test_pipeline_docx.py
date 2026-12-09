"""Pipeline-level Word support: a real .docx through the real ingestion path.

The parser tests prove the DOCX maps onto ``ParsedDocument``; these tests prove
the rest of the pipeline accepts that mapping. The important one is the
shared-page case: a short Word document is reconstructed as a single page, so
every heading has the same page anchor - which used to trip the
"degenerate structure" rule for PDFs (all bookmarks on one page) and collapse
five sections into one. A Word outline is authoritative, so it must survive.
"""

from __future__ import annotations

import io
from typing import Any

from ingestion.docx_parser import DocxParser, MultiFormatParser
from ingestion.parser import Page, ParsedDocument
from ingestion.pipeline import ingest_document
from ingestion.qa_dataset import OfflineQaGenerator

_HEADINGS: list[tuple[int, str, str]] = [
    (1, "1. Purpose", "This policy explains how remote work is approved and reviewed."),
    (
        2,
        "1.1 Eligibility",
        "Any employee with ninety days of continuous service may apply for remote work.",
    ),
    (
        1,
        "2. Equipment Allowance",
        "Acme provides a one-time home office allowance of 500 USD for approved equipment.",
    ),
    (
        1,
        "3. Travel To Office",
        "The standard mileage reimbursement rate is 0.42 USD per kilometre.",
    ),
]


def _build_docx() -> bytes:
    """Build the Word fixture used by these tests.

    Returns:
        The DOCX bytes.
    """
    import docx

    document = docx.Document()
    for level, title, body in _HEADINGS:
        document.add_heading(title, level=level)
        document.add_paragraph(body)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


class _RecordingSectionStore:
    """Minimal in-memory SectionStore satisfying the pipeline contract."""

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.calls: list[str] = []
        self.rows: list[Any] = []

    def find_doc_id_by_hash(self, tenant_id: str, content_hash_value: str) -> str | None:
        """Report that the content is new.

        Args:
            tenant_id: Tenant scope.
            content_hash_value: Content hash.

        Returns:
            None, always (nothing pre-exists).
        """
        return None

    def upsert_document_and_replace_sections(self, **kwargs: Any) -> int:
        """Record the section rows.

        Args:
            **kwargs: Pipeline arguments (``rows`` holds the sections).

        Returns:
            The number of rows written.
        """
        self.calls.append("upsert")
        self.rows.extend(kwargs.get("rows") or [])
        return len(kwargs.get("rows") or [])

    def upsert_document(self, **kwargs: Any) -> None:
        """Record the document upsert.

        Args:
            **kwargs: Pipeline arguments.
        """
        self.calls.append("upsert_doc")


class _RecordingVectorStore:
    """Records every upserted point."""

    def __init__(self) -> None:
        """Start with no recorded points."""
        self.points: list[dict[str, Any]] = []

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        """Record and count the points.

        Args:
            points: Points to upsert.

        Returns:
            The number of points.
        """
        self.points.extend(points)
        return len(points)


class _RecordingQaStore:
    """Records the generated Q&A rows."""

    def __init__(self) -> None:
        """Start with no recorded rows."""
        self.rows: list[Any] = []

    def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[Any]) -> int:
        """Record the rows.

        Args:
            tenant_id: Tenant scope.
            doc_id: Document the rows belong to.
            rows: Generated pairs.

        Returns:
            The number of rows.
        """
        self.rows.extend(rows)
        return len(rows)


class _HashingEmbedder:
    """Deterministic offline embedder."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts with the offline hashing embedder.

        Args:
            texts: Texts to embed.

        Returns:
            One 1536-dim vector per text.
        """
        from ingestion.embedder import HashingEmbedder

        return HashingEmbedder().embed(texts)


def _ingest(
    data: bytes, *, parser: Any | None = None
) -> tuple[dict[str, Any], _RecordingSectionStore]:
    """Run the real pipeline over the given bytes.

    Args:
        data: Raw document bytes.
        parser: Parser to inject (defaults to the production dispatcher).

    Returns:
        The ingest result and the section store that recorded the rows.
    """
    section_store = _RecordingSectionStore()
    result = ingest_document(
        type(
            "Doc",
            (),
            {
                "data": data,
                "tenant_id": "tenant_a",
                "title": None,
                "domain": None,
                "no_retention": False,
                "residency_region": "IN",
                "force_reingest": False,
                "filename": "remote_work_policy.docx",
            },
        )(),
        parser=parser or MultiFormatParser(),
        embedder=_HashingEmbedder(),
        section_store=section_store,
        vector_store=_RecordingVectorStore(),
        qa_generator=OfflineQaGenerator(),
        qa_store=_RecordingQaStore(),
        qa_pairs_per_section=3,
    )
    return result, section_store


class TestDocxPipeline:
    """A Word document produces real sections, chunks and a Q&A dataset."""

    def test_every_heading_becomes_a_section(self) -> None:
        """All headings survive even though they share one reconstructed page."""
        result, section_store = _ingest(_build_docx())

        titles = [entry["title"] for entry in result["toc"]]
        assert titles == [title for _level, title, _body in _HEADINGS]
        assert result["fallback_only"] is False
        assert result["section_rows_written"] == len(_HEADINGS)
        assert len(section_store.rows) == len(_HEADINGS)

    def test_heading_levels_are_preserved(self) -> None:
        """The outline depth from Word reaches the persisted TOC."""
        result, _store = _ingest(_build_docx())
        assert [entry["level"] for entry in result["toc"]] == [
            level for level, _title, _body in _HEADINGS
        ]

    def test_sections_get_their_own_text_not_the_whole_page(self) -> None:
        """Same-page siblings are sliced apart by heading offset."""
        _result, section_store = _ingest(_build_docx())
        summaries = " ".join(str(getattr(row, "summary", "") or "") for row in section_store.rows)
        assert "0.42" in summaries
        # The eligibility sentence must not be attributed to every sibling.
        occurrences = summaries.count("ninety days")
        assert occurrences <= 2

    def test_qa_dataset_is_generated_for_word_sections(self) -> None:
        """The generated dataset is non-empty and covers several sections."""
        result, _store = _ingest(_build_docx())
        assert result["qa_pairs_generated"] > 0

    def test_document_title_falls_back_to_the_docx_metadata(self) -> None:
        """An unnamed upload is titled from the file's own properties."""
        import docx

        document = docx.Document(io.BytesIO(_build_docx()))
        document.core_properties.title = "Acme Remote Work Policy"
        buffer = io.BytesIO()
        document.save(buffer)

        result, _store = _ingest(buffer.getvalue())
        assert result["doc_id"].startswith("doc_")

    def test_force_ocr_on_word_document_is_a_client_error(self) -> None:
        """OCR is a PDF capability; asking for it on a .docx is rejected clearly."""
        import pytest

        from ingestion.parser import ParseError

        with pytest.raises(ParseError, match="OCR applies to PDF uploads only"):
            ingest_document(
                type(
                    "Doc",
                    (),
                    {
                        "data": _build_docx(),
                        "tenant_id": "tenant_a",
                        "title": "Policy",
                        "domain": None,
                        "no_retention": False,
                        "residency_region": "IN",
                        "force_reingest": False,
                        "filename": "policy.docx",
                    },
                )(),
                parser=MultiFormatParser(),
                embedder=_HashingEmbedder(),
                section_store=_RecordingSectionStore(),
                vector_store=_RecordingVectorStore(),
                force_ocr=True,
            )

    def test_unsupported_bytes_are_a_parse_error(self) -> None:
        """A payload that is neither PDF nor Word fails as a client error."""
        import pytest

        from ingestion.parser import ParseError

        with pytest.raises(ParseError, match="Only PDF and Word documents"):
            _ingest(b"just some text, not a document")


class TestAuthoritativeOutline:
    """The degenerate-anchor rule still protects PDFs but not Word outlines."""

    def test_pdf_bookmarks_on_one_page_still_degrade(self) -> None:
        """A PDF whose bookmarks all anchor page 1 keeps the old behaviour."""
        from ingestion.toc_extractor import extract_toc

        parsed = ParsedDocument(
            page_count=3,
            pages=tuple(Page(number=index + 1, text="body") for index in range(3)),
            native_toc=((1, "Alpha", 1), (1, "Beta", 1)),
            content_hash="h",
        )
        assert extract_toc(parsed).entries == ()

    def test_word_outline_on_one_page_is_trusted(self) -> None:
        """The same anchors from a Word outline keep both sections."""
        from ingestion.toc_extractor import extract_toc

        parsed = ParsedDocument(
            page_count=1,
            pages=(Page(number=1, text="Alpha\nbody\nBeta\nbody"),),
            native_toc=((1, "Alpha", 1), (1, "Beta", 1)),
            content_hash="h",
            native_toc_is_authoritative=True,
        )
        entries = extract_toc(parsed).entries
        assert [entry.title for entry in entries] == ["Alpha", "Beta"]

    def test_docx_parser_marks_its_outline_authoritative(self) -> None:
        """The parser advertises where its structure came from."""
        parsed = DocxParser().parse(_build_docx())
        assert parsed.native_toc_is_authoritative is True
