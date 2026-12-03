"""Section-aware chunking tests for STORY-011 (P0-risk, AC-003).

Asserts the hard invariants: no chunk crosses a section boundary, chunking is
deterministic (stable chunk ids), chunk sizes respect the token bounds, and
every chunk carries section_id + tenant_id.
"""

from __future__ import annotations

from ingestion.chunker import (
    MAX_CHUNK_TOKENS,
    chunk_document,
    chunk_section,
    section_page_texts,
)
from ingestion.parser import Page, ParsedDocument
from ingestion.toc_extractor import TocEntry, extract_toc


def _sections(doc: ParsedDocument) -> list[tuple[str, TocEntry]]:
    """Build ``(section_id, entry)`` pairs from a document's TOC.

    Args:
        doc: Parsed document with detectable structure.

    Returns:
        Section-id-to-entry pairs for chunking.
    """
    result = extract_toc(doc)
    return [(f"sec-{i}", entry) for i, entry in enumerate(result.entries)]


def test_no_chunk_crosses_a_section_boundary(scenario_a_doc: ParsedDocument) -> None:
    """Every chunk's page lies inside exactly one section's page range."""
    sections = _sections(scenario_a_doc)
    section_by_id = {sid: entry for sid, entry in sections}

    chunks = chunk_document(scenario_a_doc, sections, doc_id="doc-1", tenant_id="t1")

    assert chunks
    for chunk in chunks:
        entry = section_by_id[chunk.section_id]
        assert entry.page_start <= chunk.page <= entry.page_end


def test_chunking_is_deterministic_stable_ids(scenario_a_doc: ParsedDocument) -> None:
    """Re-chunking identical input yields identical ordered chunk ids."""
    sections = _sections(scenario_a_doc)

    first = chunk_document(scenario_a_doc, sections, doc_id="doc-1", tenant_id="t1")
    second = chunk_document(scenario_a_doc, sections, doc_id="doc-1", tenant_id="t1")

    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]


def test_every_chunk_has_section_id_and_tenant_id(scenario_a_doc: ParsedDocument) -> None:
    """Every chunk carries a non-empty section_id and the owning tenant_id."""
    sections = _sections(scenario_a_doc)

    chunks = chunk_document(scenario_a_doc, sections, doc_id="doc-1", tenant_id="tenant-x")

    assert chunks
    for chunk in chunks:
        assert chunk.section_id
        assert chunk.tenant_id == "tenant-x"


def test_chunk_size_respects_max_token_bound(scenario_a_doc: ParsedDocument) -> None:
    """No chunk exceeds the maximum token budget."""
    sections = _sections(scenario_a_doc)

    chunks = chunk_document(scenario_a_doc, sections, doc_id="doc-1", tenant_id="t1")

    for chunk in chunks:
        assert chunk.token_count <= MAX_CHUNK_TOKENS


def test_section_with_no_pages_produces_no_chunks(scenario_a_doc: ParsedDocument) -> None:
    """A section pointing at an empty page range yields zero chunks, no error."""
    result = extract_toc(scenario_a_doc)
    entry = result.entries[0]
    empty = type(entry)(level=entry.level, title=entry.title, page_start=99, page_end=99)

    chunks = chunk_section(scenario_a_doc, empty, doc_id="doc-1", tenant_id="t1")

    assert chunks == []


class TestSharedPageSlicing:
    """Sections that share a page must not share the same page text."""

    @staticmethod
    def _doc() -> ParsedDocument:
        """Build a one-page document whose two sections share page 4.

        Returns:
            A parsed document with two headings on one page.
        """
        page = Page(
            number=4,
            text=(
                "2.5Decoding At test time RAG-Token needs beam search. "
                "3Experiments We evaluate on open-domain QA tasks."
            ),
        )
        return ParsedDocument(page_count=4, pages=(page,), native_toc=(), content_hash="x")

    def test_each_section_starts_at_its_own_heading(self) -> None:
        entries = [
            TocEntry(level=1, title="2.5 Decoding", page_start=4, page_end=4),
            TocEntry(level=1, title="3 Experiments", page_start=4, page_end=4),
        ]
        segments = section_page_texts(self._doc(), entries)

        assert segments[0][0][1].startswith("2.5Decoding")
        assert "Experiments" not in segments[0][0][1]
        assert segments[1][0][1].startswith("3Experiments")

    def test_extend_to_children_covers_the_subtree(self) -> None:
        entries = [
            TocEntry(level=1, title="2 Methods", page_start=1, page_end=1),
            TocEntry(level=2, title="2.1 Models", page_start=2, page_end=2),
            TocEntry(level=2, title="2.2 Training", page_start=3, page_end=3),
            TocEntry(level=1, title="3 Experiments", page_start=4, page_end=4),
        ]
        doc = ParsedDocument(
            page_count=4,
            pages=tuple(
                Page(number=n, text=f"2 Methods 2.1 Models 2.2 Training 3 Experiments page{n}")
                if n == 1
                else Page(number=n, text=f"page{n} " + "words " * 20)
                for n in range(1, 5)
            ),
            native_toc=(),
            content_hash="x",
        )

        plain = section_page_texts(doc, entries)
        extended = section_page_texts(doc, entries, extend_to_children=True)

        assert [number for number, _ in plain[0]] == [1]
        assert [number for number, _ in extended[0]] == [1, 2, 3]

    def test_chunks_of_shared_page_do_not_duplicate_text(self) -> None:
        doc = self._doc()
        entries = [
            TocEntry(level=1, title="2.5 Decoding", page_start=4, page_end=4),
            TocEntry(level=1, title="3 Experiments", page_start=4, page_end=4),
        ]
        chunks = chunk_document(
            doc,
            [("sec_a", entries[0]), ("sec_b", entries[1])],
            doc_id="doc-1",
            tenant_id="t1",
        )

        texts = [chunk.text for chunk in chunks]
        assert len(texts) == len(set(texts))
        assert all(chunk.page == 4 for chunk in chunks)
