"""Section-aware chunking (STORY-011, FR-003, P0-risk).

Splits each section's text into chunks of roughly 100-512 tokens, where every
chunk is bounded strictly within a single section's page range. The hard
invariant - enforced by an assertion and a boundary check - is that NO chunk
crosses a section boundary, because the router's ``section_id IN (...)`` scope
filter is only sound when each chunk belongs to exactly one section.

Chunking is deterministic: the same section text yields the same chunk ids
(stable SHA-256 over ``doc_id|section_id|page|ordinal|text``), so the STORY-011
golden fixtures reproduce exactly. Every chunk carries the universal
``section_id`` plus ``doc_id``, ``page`` and ``tenant_id`` so the downstream
Qdrant payload is complete. Chunk text is runtime data, never PII in fixtures.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass

from ingestion.parser import ParsedDocument
from ingestion.toc_extractor import TocEntry

logger = logging.getLogger(__name__)

MIN_CHUNK_TOKENS: int = 100
"""Soft lower bound on chunk size; a sub-MIN remainder is allowed only as the final
chunk at a section end (the MAX upper bound is always hard, never the MIN)."""

MAX_CHUNK_TOKENS: int = 512
"""Upper bound on chunk size (token budget per chunk)."""

_WORD_RE = re.compile(r"\S+")
"""Whitespace-delimited token approximation used for sizing (no model tokenizer)."""

_HEADING_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
"""Tokens used to locate a heading inside its page text."""

_HEADING_GAP_RE = re.compile(r"[^A-Za-z0-9]{0,8}")
"""Maximal separator allowed between two heading tokens when matching title to page text.

PDF text loses the space after a section number and may break a heading across
lines, so ``"2.1 Models"`` has to match ``"2.1Models"`` and ``"2.1\nModels"``.
"""


@dataclass(frozen=True)
class Chunk:
    """A section-bounded chunk ready for embedding and Qdrant upsert.

    Attributes:
        chunk_id: Stable, content-derived id (idempotency + golden fixtures).
        section_id: Owning section's universal key (never spans two sections).
        doc_id: Owning document id.
        tenant_id: Owning tenant; the IDOR isolation key on every chunk.
        page: One-based page the chunk's text starts on (within the section).
        text: The chunk text (runtime data).
        token_count: Approximate token count for the chunk.
    """

    chunk_id: str
    section_id: str
    doc_id: str
    tenant_id: str
    page: int
    text: str
    token_count: int


def _chunk_id(doc_id: str, section_id: str, page: int, ordinal: int, text: str) -> str:
    """Compute a stable chunk id from its identity and content.

    Deterministic over ``doc_id|section_id|page|ordinal|text`` so re-running the
    pipeline on identical input reproduces identical ids (idempotent upsert,
    STORY-003; reproducible golden fixtures, STORY-011).

    Args:
        doc_id: Owning document id.
        section_id: Owning section id.
        page: Page the chunk starts on.
        ordinal: Zero-based chunk ordinal within the section.
        text: Chunk text.

    Returns:
        Hex SHA-256 digest serving as the chunk id.
    """
    key = f"{doc_id}|{section_id}|{page}|{ordinal}|{text}".encode()
    return hashlib.sha256(key).hexdigest()


def _heading_offset(page_text: str, title: str, start: int = 0) -> int:
    """Return the offset where *title* starts inside *page_text*, or -1.

    Matching is token-based and tolerates any small non-alphanumeric separator, so
    it finds headings whose number and text were glued together by the PDF text
    extractor (``"3.1Experimental"``) or split across lines.

    Args:
        page_text: The page's flattened text.
        title: The section title to find.
        start: Offset to search from (skip earlier duplicates, e.g. a reference).

    Returns:
        Character offset of the match, or -1 when the title is not on this page.
    """
    tokens = _HEADING_TOKEN_RE.findall(title)
    if not tokens:
        return -1
    pattern = _HEADING_GAP_RE.pattern.join(re.escape(token) for token in tokens)
    match = re.compile(pattern, re.IGNORECASE).search(page_text, start)
    return match.start() if match else -1


def section_page_texts(
    doc: ParsedDocument,
    entries: tuple[TocEntry, ...] | list[TocEntry],
    extend_to_children: bool = False,
) -> list[list[tuple[int, str]]]:
    """Return each section's own ``(page, text)`` segments in document order.

    Sections can share a page (every two-column paper has several headings on one
    page, and keeping them is what preserves routing granularity). Naively taking
    the whole page range would then give the same page to every sibling, duplicating
    content across sections and polluting their summaries. This function slices the
    start page at each heading offset, so a section's text begins at its own heading
    and ends where the next heading on that page begins.

    Entries are processed in TOC order; a heading that cannot be located in its
    page text falls back to the page's full text (no content is ever dropped just
    because a title could not be matched).

    Args:
        doc: Parsed document.
        entries: Resolved TOC entries (document order).
        extend_to_children: When True a parent section's text runs to the page
            before its next sibling-or-higher heading, so it covers its whole
            subtree. Use this for routing summaries (a question about a parent
            heading is answered by its children's text) but NOT for chunking
            (chunks must stay inside the persisted page range).

    Returns:
        One list of ``(page_number, text)`` segments per entry, same order.
    """
    pages = {page.number: page for page in doc.pages}
    ordered = list(entries)
    # page number -> [(offset, entry index)] for entries that start on that page
    starts: dict[int, list[tuple[int, int]]] = {}
    for index, entry in enumerate(ordered):
        page = pages.get(entry.page_start)
        if page is None:
            continue
        offset = _heading_offset(page.text, entry.title)
        if offset >= 0:
            starts.setdefault(entry.page_start, []).append((offset, index))
    for offsets in starts.values():
        offsets.sort()

    segments: list[list[tuple[int, str]]] = []
    for index, entry in enumerate(ordered):
        own_offsets = starts.get(entry.page_start, [])
        own_offset = next((off for off, idx in own_offsets if idx == index), -1)
        end_page = entry.page_end
        if extend_to_children:
            end_page = _subtree_end_page(ordered, index, doc.page_count)
        result: list[tuple[int, str]] = []
        for number in range(entry.page_start, end_page + 1):
            page = pages.get(number)
            if page is None:
                continue
            text = page.text
            if number == entry.page_start and own_offset >= 0:
                later = [off for off, _idx in own_offsets if off > own_offset]
                end = min(later) if later else len(text)
                text = text[own_offset:end]
            result.append((number, text))
        segments.append(result)
    return segments


def _subtree_end_page(
    entries: list[TocEntry], index: int, page_count: int
) -> int:
    """Return the last page covered by an entry and its descendants.

    Args:
        entries: TOC entries in document order.
        index: The entry whose subtree end is wanted.
        page_count: Total pages (final fallback).

    Returns:
        Last page before the next entry at the same or a higher level.
    """
    entry = entries[index]
    end = page_count
    for later in entries[index + 1 :]:
        if later.level <= entry.level:
            end = max(entry.page_start, later.page_start - 1)
            break
    return max(entry.page_end, end)


def _section_page_text(doc: ParsedDocument, entry: TocEntry) -> list[tuple[int, str]]:
    """Collect ``(page_number, page_text)`` for the section's page range.

    Only pages inside ``[page_start, page_end]`` are returned, which is what
    keeps a chunk from ever reaching another section's pages.

    Args:
        doc: Parsed document.
        entry: The section whose pages are collected.

    Returns:
        Ordered ``(page_number, page_text)`` pairs for the section.
    """
    pages: list[tuple[int, str]] = []
    for page in doc.pages:
        if not (entry.page_start <= page.number <= entry.page_end):
            continue
        if not page.text.strip():
            logger.warning(
                "Page %d in section '%s' has no extractable text (image-only?) - skipping",
                page.number,
                getattr(entry, "title", "unknown"),
            )
            continue
        pages.append((page.number, page.text))
    return pages


def _split_words(text: str) -> list[str]:
    """Tokenize text into whitespace-delimited words.

    Args:
        text: Text to split.

    Returns:
        List of word tokens (order preserved).
    """
    return _WORD_RE.findall(text)


def chunk_section(
    doc: ParsedDocument,
    entry: TocEntry,
    doc_id: str,
    tenant_id: str,
    section_id: str | None = None,
    pages: list[tuple[int, str]] | None = None,
) -> list[Chunk]:
    """Chunk a single section's text within its page range only.

    Words are grouped into windows of at most ``MAX_CHUNK_TOKENS`` tokens. The hard
    invariant is that no emitted chunk ever exceeds ``MAX_CHUNK_TOKENS``; a trailing
    remainder below ``MIN_CHUNK_TOKENS`` is emitted as its own short final chunk at
    the section end rather than extending the prior window past the maximum. Page
    attribution uses the page on which the window's first word lies, and is always
    within the section's range.

    Args:
        doc: Parsed document.
        entry: Section to chunk.
        doc_id: Owning document id.
        tenant_id: Owning tenant id (stamped on every produced chunk).
        section_id: Owning section's universal key bound onto every chunk; when
            omitted a deterministic id is derived from the document and page
            range so standalone chunking still tags each chunk.
        pages: Pre-sliced ``(page, text)`` segments from
            :func:`section_page_texts`. When omitted the whole page range is used,
            which is only safe for documents whose sections never share a page.

    Returns:
        Section-bounded chunks (possibly empty when the section has no text).
    """
    resolved_section_id = section_id or (
        "sec_" + _chunk_id(doc_id, "section", entry.page_start, entry.page_end, entry.title)
    )
    page_words: list[tuple[int, str]] = []
    for page_number, page_text in (
        pages if pages is not None else _section_page_text(doc, entry)
    ):
        for word in _split_words(page_text):
            page_words.append((page_number, word))

    chunks: list[Chunk] = []
    ordinal = 0
    cursor = 0
    total = len(page_words)
    while cursor < total:
        window = page_words[cursor : cursor + MAX_CHUNK_TOKENS]
        start_page = window[0][0]
        text = " ".join(word for _, word in window)
        chunk_id = _chunk_id(doc_id, resolved_section_id, start_page, ordinal, text)
        chunks.append(
            Chunk(
                chunk_id=chunk_id,
                section_id=resolved_section_id,
                doc_id=doc_id,
                tenant_id=tenant_id,
                page=start_page,
                text=text,
                token_count=len(window),
            )
        )
        cursor += len(window)
        ordinal += 1
    return chunks


class SectionBoundaryError(AssertionError):
    """Raised when a produced chunk would cross a section boundary (P0 invariant).

    Subclasses ``AssertionError`` so existing assert-based callers and tests still
    catch it, while the check itself runs unconditionally (not stripped under
    ``python -O``), keeping the STORY-011 no-cross-boundary guarantee hard.
    """


def _assert_section_bound(
    chunk: Chunk, entry: TocEntry, section_id: str, tenant_id: str
) -> None:
    """Verify a chunk stays inside its section and carries its keys.

    Args:
        chunk: The produced chunk to validate.
        entry: The owning section's TOC entry (page range source of truth).
        section_id: Expected owning section id.
        tenant_id: Expected owning tenant id.

    Raises:
        SectionBoundaryError: If the chunk's section/tenant tag is wrong or its
            page falls outside the section's inclusive page range.
    """
    if chunk.section_id != section_id:
        raise SectionBoundaryError("chunk section_id mismatch")
    if chunk.tenant_id != tenant_id:
        raise SectionBoundaryError("chunk missing tenant_id")
    if not (entry.page_start <= chunk.page <= entry.page_end):
        raise SectionBoundaryError("chunk crosses a section boundary")


def chunk_document(
    doc: ParsedDocument,
    sections: list[tuple[str, TocEntry]],
    doc_id: str,
    tenant_id: str,
) -> list[Chunk]:
    """Chunk every section, asserting no chunk crosses a section boundary.

    Args:
        doc: Parsed document.
        sections: ``(section_id, TocEntry)`` pairs to chunk; the ``section_id``
            is the persisted universal key bound onto every chunk of that entry.
        doc_id: Owning document id.
        tenant_id: Owning tenant id, stamped on every chunk.

    Returns:
        All section-bounded chunks across the document, in section order.

    Raises:
        SectionBoundaryError: If any produced chunk's page falls outside its
            section page range (a cross-boundary chunk), or lacks section/tenant
            tags. Subclasses ``AssertionError`` for assert-style callers.
    """
    all_chunks: list[Chunk] = []
    entries = [entry for _section_id, entry in sections]
    segmented = section_page_texts(doc, entries)
    for (section_id, entry), pages in zip(sections, segmented, strict=True):
        section_chunks = chunk_section(
            doc, entry, doc_id, tenant_id, section_id=section_id, pages=pages
        )
        for chunk in section_chunks:
            _assert_section_bound(chunk, entry, section_id, tenant_id)
        all_chunks.extend(section_chunks)
    return all_chunks
