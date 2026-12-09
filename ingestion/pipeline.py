"""Ingestion pipeline orchestration (STORY-003/008/009/011).

Implements the data-engineer-owned ``ingest_document`` entry point that backend
calls: parse -> TOC -> section-aware chunk -> embed -> upsert, writing section
rows to Postgres (via ``db.models``) and chunk points to Qdrant (payload
``{chunk_id, section_id, doc_id, tenant_id, page}``, AGREED CONTRACT).

Invariants enforced here:
    * Idempotent on content hash - a re-upload of identical bytes reuses the same
      ``doc_id`` and produces the same deterministic chunk point ids, so no
      duplicate points are created (OAQ-1, STORY-003).
    * No chunk crosses a section boundary - delegated to and asserted by
      ``chunker.chunk_document`` (STORY-011 P0 invariant).
    * Scenario C documents are returned ``fallback_only=True`` and persist no
      sections (whole-document RAG path).
    * ``no_retention`` purges raw bytes and skips persistence so nothing is
      retained (DPDP no-retention mode).

The Postgres section store and the Qdrant vector store are accessed through the
``SectionStore`` and ``VectorStore`` Protocols so tests inject in-memory fakes
with no network, no real key, and no live database.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from ingestion.chunker import Chunk, chunk_document, section_page_texts
from ingestion.docx_parser import PDF_FORMAT, sniff_format
from ingestion.embedder import EMBEDDING_DIM, Embedder, EmbedderDimensionError
from ingestion.ids import (
    WHOLE_DOCUMENT_SECTION_TITLE,
    doc_id_for,
    section_id_for,
    whole_document_section_id,
)
from ingestion.ocr import OcrProvider, apply_ocr
from ingestion.parser import ParsedDocument, ParseError, Parser, content_hash
from ingestion.qa_dataset import (
    DEFAULT_QA_PER_SECTION,
    QaGenerator,
    QaPairStore,
    build_qa_dataset,
)
from ingestion.toc_extractor import LlmRefiner, TocEntry, extract_toc
from ingestion.tokenization import TOKEN_RE as _TOKEN_RE

_log = logging.getLogger(__name__)

_EMBED_BATCH_SIZE: int = 256
"""Maximum number of chunk texts sent to the embedder in a single call (Fix #247)."""

_DOC_ID_NAMESPACE = uuid.UUID("6ba7b811-9dad-11d1-80b4-00c04fd430c8")
"""Stable namespace so a content hash maps to a deterministic doc_id (idempotency).

Retained for backward-compatible imports; the authoritative id format now lives in
``ingestion.ids`` (the single source of truth shared with the backend adapter).
"""


@dataclass(frozen=True)
class IngestInput:
    """Input to ``ingest_document``.

    Attributes:
        data: Raw PDF bytes (runtime data, never prompt context).
        tenant_id: Owning tenant; stamped on the document, sections, and every
            chunk payload (mandatory IDOR isolation key).
        title: Optional document title (structural metadata).
        domain: Optional domain tag.
        no_retention: When True, no raw bytes are retained and no rows/points are
            persisted (DPDP no-retention mode); the toc is still returned.
        residency_region: DPDP data-residency region (FR-028); persisted
            atomically with the Postgres document row so no split-brain can
            occur between the Qdrant upsert and a subsequent residency update
            (issue #205).
    """

    data: bytes
    tenant_id: str
    title: str | None = None
    domain: str | None = None
    no_retention: bool = False
    force_reingest: bool = False
    residency_region: str = "GLOBAL"
    filename: str | None = None


@dataclass
class SectionRow:
    """A section row to persist in Postgres (mirrors ``db.models.Section``).

    Attributes:
        section_id: Universal key (deterministic from doc + ordinal).
        doc_id: Owning document id.
        tenant_id: Owning tenant id (IDOR guard).
        title: Section title.
        level: Hierarchy level.
        page_start: Inclusive first page.
        page_end: Inclusive last page.
    """

    section_id: str
    doc_id: str
    tenant_id: str
    title: str
    level: int
    page_start: int
    page_end: int
    summary: str | None = None


@runtime_checkable
class SectionStore(Protocol):
    """Postgres-facing port for documents + sections (idempotent on hash).

    A fake implementing this Protocol lets the pipeline be tested without a live
    database. Production wiring is a thin SQLAlchemy adapter over ``db.models``.
    """

    def find_doc_id_by_hash(self, tenant_id: str, content_hash_value: str) -> str | None:
        """Return an existing ``doc_id`` for this tenant + content hash, or None.

        Args:
            tenant_id: Owning tenant.
            content_hash_value: SHA-256 content hash of the upload.

        Returns:
            The existing document id for an identical prior upload, else None.
        """
        ...

    def load_toc(self, tenant_id: str, doc_id: str) -> tuple[list[SectionRow], int]:
        """Load the persisted TOC and page count for an existing document.

        Needed by the idempotent re-upload path: a deduplicated upload must return
        the SAME ``toc``/``total_pages`` as the original ingest, otherwise clients
        receive an empty structure on a 200 and cannot route.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: The existing document id.

        Returns:
            ``(section_rows_in_page_order, total_pages)``.
        """
        ...

    def upsert_document(
        self,
        doc_id: str,
        tenant_id: str,
        title: str | None,
        domain: str | None,
        total_pages: int,
        content_hash_value: str | None,
        ingest_status: str,
        fallback_only: bool,
        residency_region: str = "GLOBAL",
    ) -> None:
        """Create or update the document row (tenant-scoped).

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant.
            title: Optional title.
            domain: Optional domain.
            total_pages: Page count.
            content_hash_value: Content hash (None in no-retention mode).
            ingest_status: One of ``db.models.INGEST_STATUS_VALUES``.
            fallback_only: True when no structure was detected (Scenario C).
            residency_region: DPDP data-residency region (FR-028); defaults to GLOBAL.
        """
        ...

    def replace_sections(self, tenant_id: str, doc_id: str, rows: list[SectionRow]) -> int:
        """Replace all sections for ``doc_id`` with ``rows`` (idempotent).

        Args:
            tenant_id: Owning tenant (cross-tenant delete guard).
            doc_id: Document whose sections are replaced.
            rows: New section rows.

        Returns:
            The number of section rows written.
        """
        ...

    def upsert_document_and_replace_sections(
        self,
        doc_id: str,
        tenant_id: str,
        title: str | None,
        domain: str | None,
        total_pages: int,
        content_hash_value: str | None,
        ingest_status: str,
        fallback_only: bool,
        rows: list[SectionRow],
        residency_region: str = "GLOBAL",
    ) -> int:
        """Atomically upsert the document row and replace its sections.

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant.
            title: Optional title.
            domain: Optional domain.
            total_pages: Page count.
            content_hash_value: Content hash (None in no-retention mode).
            ingest_status: One of the INGEST_STATUS_VALUES constants.
            fallback_only: True when no structure was detected (Scenario C).
            rows: New section rows to persist.
            residency_region: DPDP data-residency region (FR-028); defaults to GLOBAL.

        Returns:
            The number of section rows written.
        """
        ...

    def update_residency_region(self, doc_id: str, tenant_id: str, residency_region: str) -> None:
        """Manually correct the residency_region for an already-ingested document (DPDP FR-028).

        ``ingest_document`` now persists ``residency_region`` on every write path via
        ``upsert_document`` and ``upsert_document_and_replace_sections``, so this method
        is no longer part of the ingest write path; it remains as an administrative
        correction hook for out-of-band residency reassignment.

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant (IDOR guard).
            residency_region: One of IN, EU, US, GLOBAL.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        ...


@runtime_checkable
class VectorStore(Protocol):
    """Qdrant-facing port for idempotent chunk-point upsert.

    A fake implementing this Protocol lets the pipeline be tested without a live
    Qdrant. Production wiring upserts ``PointStruct`` records keyed by the
    deterministic chunk point id.
    """

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        """Upsert chunk points (deterministic ids make this idempotent).

        Args:
            points: Each a dict with ``id``, ``vector`` and ``payload`` keys; the
                payload is exactly ``{chunk_id, section_id, doc_id, tenant_id, page}``.

        Returns:
            The number of points upserted.
        """
        ...


@dataclass
class IngestResult:
    """Return shape of ``ingest_document`` (interface contract).

    Attributes:
        doc_id: Document id (reused on idempotent re-upload).
        toc: Resolved TOC entries serialized as ``{level, title, page_start,
            page_end}`` dicts.
        section_rows_written: Number of section rows persisted (0 in fallback /
            no-retention).
        chunks_upserted: Number of chunk points upserted (0 in fallback /
            no-retention).
        fallback_only: True for Scenario C (whole-document RAG path).
        total_pages: Actual page count from the parsed document (correct for all
            scenarios including Scenario C where toc is empty).
        pre_existing: True when the content hash was already present in the store
            before this ingest run (used to determine the dedup response code).
    """

    doc_id: str
    toc: list[dict[str, Any]] = field(default_factory=list)
    section_rows_written: int = 0
    chunks_upserted: int = 0
    qa_pairs_generated: int = 0
    fallback_only: bool = False
    total_pages: int = 0
    pre_existing: bool = False
    title: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Return the result as the plain dict the contract specifies.

        Returns:
            ``{doc_id, toc, section_rows_written, chunks_upserted,
            qa_pairs_generated, fallback_only, total_pages, pre_existing,
            title}``.
        """
        return {
            "doc_id": self.doc_id,
            "toc": self.toc,
            "section_rows_written": self.section_rows_written,
            "chunks_upserted": self.chunks_upserted,
            "qa_pairs_generated": self.qa_pairs_generated,
            "fallback_only": self.fallback_only,
            "total_pages": self.total_pages,
            "pre_existing": self.pre_existing,
            "title": self.title,
        }


def _report(
    progress: Callable[[str, dict[str, Any]], None] | None,
    step: str,
    **detail: Any,
) -> None:
    """Emit one pipeline-progress event, never failing the ingest on errors.

    Args:
        progress: Optional observer callback ``(step, detail)``.
        step: Machine-readable stage name (``parse``, ``toc``, ``sections``,
            ``embedding``, ``indexing``, ``qa_dataset``, ``done``).
        detail: Stage payload (counts, page ranges, flags).
    """
    if progress is None:
        return
    try:
        progress(step, dict(detail))
    except Exception:
        _log.warning("progress observer raised at step=%s; continuing", step, exc_info=True)


def _deterministic_doc_id(
    tenant_id: str, content_hash_value: str, generation: int = 0
) -> str:
    """Derive the canonical, prefixed ``doc_id`` from tenant + content hash.

    Thin wrapper over the single source of truth ``ingestion.ids.doc_id_for`` so
    the pipeline and backend adapter never diverge. Ensures a re-upload of
    identical content for the same tenant maps to the same document id even before
    the store dedup lookup (defense in depth, OAQ-1). ``generation`` maps a
    post-erasure re-upload to a fresh ``doc_<digest>g<n>`` id so the tombstone's
    identity is never resurrected while the user can still re-ingest their file.

    Args:
        tenant_id: Owning tenant.
        content_hash_value: SHA-256 content hash.
        generation: Count of tombstoned prior generations (0 = never erased).

    Returns:
        A deterministic ``doc_<32 hex>[g<n>]`` id matching ``^doc_[A-Za-z0-9]{6,}$``.
    """
    return doc_id_for(tenant_id, content_hash_value, generation)


def _section_id(doc_id: str, ordinal: int) -> str:
    """Derive the canonical, prefixed ``section_id`` for the nth section.

    Thin wrapper over the single source of truth ``ingestion.ids.section_id_for``.

    Args:
        doc_id: Owning document id.
        ordinal: Zero-based section ordinal.

    Returns:
        A deterministic ``sec_<32 hex>`` id matching ``^sec_[A-Za-z0-9]+$``.
    """
    return section_id_for(doc_id, ordinal)


def _toc_to_dicts(entries: tuple[TocEntry, ...]) -> list[dict[str, Any]]:
    """Serialize TOC entries to the contract's dict shape.

    Args:
        entries: Resolved TOC entries.

    Returns:
        ``{level, title, page_start, page_end}`` dicts in order.
    """
    return [
        {
            "level": entry.level,
            "title": entry.title,
            "page_start": entry.page_start,
            "page_end": entry.page_end,
        }
        for entry in entries
    ]


"""Token pattern mirroring ``retrieval.lexical`` (identifiers, decimals kept)."""

_SUMMARY_STOPWORDS = frozenset(
    """a an and are as at be by can could do does for from has have how i if in into is
    it its may me must no not of on or our should so than that the their them then there
    these they this those to was we were what when where which who why will with would
    you your we our they their""".split()
)
"""Stopwords removed before section-keyword extraction."""

_SUMMARY_CHARS: int = 160
"""Length of the extractive display snippet in a section summary."""

_SUMMARY_KEYWORDS: int = 14
"""Number of tf-idf section keywords appended to the summary for routing."""


def _section_keywords(
    texts: list[str],
    index: int,
    k: int = _SUMMARY_KEYWORDS,
    *,
    per_section: list[Counter] | None = None,
    document_frequency: Counter | None = None,
) -> list[str]:
    """Return the ``k`` most discriminative terms of one section (routing signal).

    The router (title-only) cannot match a query whose vocabulary lives deep in a
    section body: "dimension of the model's hidden layers" never appears in the
    title "Encoder and Decoder Stacks". A compact tf-idf keyword tail gives the
    router the section's whole vocabulary at ~10 tokens of cost, without sending
    the body through the routing prompt.

    IDF is computed ACROSS sections (not within one), so a term is rewarded for
    being distinctive of this section relative to its siblings - the standard
    tf-idf section-signature construction.

    Performance: tokenising every section is O(total text) and this function is
    called once PER section, so callers that keyword many sections must pass the
    precomputed ``per_section`` counts and ``document_frequency`` (prodtest
    finding F2: recomputing them per call made ingestion O(N²) in section count
    and a 3074-page manual never finished).

    Args:
        texts: Full text of every section, in document order.
        index: The section whose keywords are wanted.
        k: Number of keywords to return.
        per_section: Optional precomputed per-section token Counter list.
        document_frequency: Optional precomputed term-document-frequency Counter.

    Returns:
        Keywords in descending tf-idf order (empty when the section is empty).
    """
    if not texts or not (0 <= index < len(texts)):
        return []
    if per_section is None or document_frequency is None:
        per_section = [Counter(_TOKEN_RE.findall(text.lower())) for text in texts]
        document_frequency = Counter()
        for counts in per_section:
            document_frequency.update(counts.keys())
    total = max(len(texts), 1)
    own = per_section[index]
    if not own:
        return []
    scored: list[tuple[float, str]] = []
    for term, frequency in own.items():
        if term in _SUMMARY_STOPWORDS or len(term) < 3 or term.isdigit():
            continue
        if term.startswith(("figure", "table", "et", "al")):
            continue
        idf = math.log((total + 1) / (document_frequency.get(term, 0) + 1)) + 1.0
        scored.append((frequency * idf, term))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [term for _score, term in scored[:k]]


def _extractive_summary(heading: str, text: str, limit: int = _SUMMARY_CHARS) -> str | None:
    """Build a deterministic, LLM-free section summary from its own text.

    The router's TOC digest carries ``summary`` per section; without it, routing
    can only match the short title (e.g. a query about RAG formulations cannot
    match the title "2 Methods"). Deriving the summary from the section's first
    lines is cheap, deterministic, and never invents content (NFR-004).

    Args:
        heading: The section title (stripped from the text when it repeats).
        text: The section's page text.
        limit: Maximum summary length in characters.

    Returns:
        A one-paragraph summary, or None when the section carries no text.
    """
    body = " ".join(text.split())
    if not body:
        return None
    title_norm = " ".join(heading.split())
    if title_norm:
        # Sections share pages with their neighbours: the page text of "2 Methods"
        # begins with the tail of "1 Introduction". Anchor the summary at the
        # heading's own position so the summary describes THIS section.
        position = body.lower().find(title_norm.lower())
        if position >= 0:
            body = body[position + len(title_norm):]
        elif body.lower().startswith(title_norm.lower()):
            body = body[len(title_norm):]
    body = body.strip(" .-:|")
    if not body:
        return None
    if len(body) <= limit:
        return body
    truncated = body[:limit]
    cut = truncated.rfind(" ")
    return truncated[: cut if cut > limit * 0.6 else limit].rstrip(" ,;:-") + "…"


def _effective_section_end(
    entries: tuple[TocEntry, ...], index: int, page_count: int
) -> int:
    """Return the last page that belongs to a section's body.

    A heading's body runs until the next heading at the same or a higher level
    (the standard "heading to sibling" span). Without this, a heading-only parent
    such as "2 Methods" owns a single page while its actual content lives in
    subsections - its summary would then describe only the preceding section's
    tail, which destroys routing for parent-level questions.

    Args:
        entries: Resolved TOC entries in document order.
        index: The entry whose body end is wanted.
        page_count: Total pages in the document.

    Returns:
        The inclusive last page of the entry's body.
    """
    entry = entries[index]
    end = page_count
    for later in entries[index + 1 :]:
        if later.level <= entry.level:
            end = max(entry.page_start, later.page_start - 1)
            break
    return max(entry.page_end, end)


def _section_texts(
    doc: ParsedDocument, entries: tuple[TocEntry, ...]
) -> list[str]:
    """Return the body text for each TOC entry (heading to next sibling heading).

    Page ranges are only half the story: several sections can start on the same
    page, and a heading can start mid-page. The chunker already slices each
    section's own text out of a shared page (:func:`ingestion.chunker
    .section_page_texts`); routing summaries use the same slices so a section's
    summary describes ITS text instead of the tail of the previous section
    (which is what made the offline router pick the wrong section).

    Args:
        doc: The parsed document.
        entries: Resolved TOC entries.

    Returns:
        One text blob per entry, in the same order.
    """
    segments = section_page_texts(doc, entries, extend_to_children=True)
    return [" ".join(text for _number, text in segment) for segment in segments]


def _build_section_rows(
    doc_id: str,
    tenant_id: str,
    entries: tuple[TocEntry, ...],
    section_texts: list[str] | None = None,
    keyword_texts: list[str] | None = None,
) -> list[tuple[SectionRow, TocEntry]]:
    """Pair each TOC entry with its persistable section row.

    Args:
        doc_id: Owning document id.
        tenant_id: Owning tenant id.
        entries: Resolved TOC entries.
        section_texts: Page text per entry, used to derive the router summary.
        keyword_texts: Full text per entry (may differ from ``section_texts`` when
            page ranges are truncated); defaults to ``section_texts``.

    Returns:
        ``(SectionRow, TocEntry)`` pairs sharing a deterministic ``section_id``.
    """
    pairs: list[tuple[SectionRow, TocEntry]] = []
    corpus = keyword_texts if keyword_texts is not None else section_texts or []
    # Tokenise the keyword corpus ONCE and share the counts across every
    # section's tf-idf computation (O(total text) total, not O(N²) in sections).
    per_section_counts: list[Counter] | None = None
    doc_frequency: Counter | None = None
    if corpus:
        per_section_counts = [Counter(_TOKEN_RE.findall(text.lower())) for text in corpus]
        doc_frequency = Counter()
        for counts in per_section_counts:
            doc_frequency.update(counts.keys())
    for ordinal, entry in enumerate(entries):
        section_id = _section_id(doc_id, ordinal)
        text = section_texts[ordinal] if section_texts and ordinal < len(section_texts) else ""
        snippet = _extractive_summary(entry.title, text) if text else None
        keywords = (
            _section_keywords(
                corpus, ordinal, per_section=per_section_counts, document_frequency=doc_frequency
            )
            if corpus
            else []
        )
        summary = " | ".join(
            part for part in (snippet, " ".join(keywords)) if part
        ) or None
        row = SectionRow(
            section_id=section_id,
            doc_id=doc_id,
            tenant_id=tenant_id,
            title=entry.title,
            level=entry.level,
            page_start=entry.page_start,
            page_end=entry.page_end,
            summary=summary,
        )
        pairs.append((row, entry))
    return pairs


def _validate_embed_dimension(vectors: list[list[float]]) -> list[list[float]]:
    """Validate every embedding vector at the embed -> upsert boundary.

    This is the authoritative dimension guard: every vector produced by ANY embedder
    implementation converges here before points are built, so a bare adapter (one not
    wrapped in ``FallbackEmbedder``) that returns wrong-dimension vectors is rejected
    rather than silently upserted into the ``EMBEDDING_DIM``-sized Qdrant collection.

    Args:
        vectors: Vectors returned by ``embedder.embed(...)``.

    Returns:
        The same vectors unchanged when every length equals ``EMBEDDING_DIM``.

    Raises:
        EmbedderDimensionError: If any vector's length differs from ``EMBEDDING_DIM``.
    """
    for vector in vectors:
        if len(vector) != EMBEDDING_DIM:
            raise EmbedderDimensionError(
                f"embedder returned a {len(vector)}-dim vector; "
                f"expected {EMBEDDING_DIM} (Qdrant collection size)."
            )
    return vectors


def _section_row_to_toc(row: SectionRow) -> dict[str, Any]:
    """Project a persisted section row back onto the TOC contract shape.

    Args:
        row: A persisted section row.

    Returns:
        ``{section_id, level, title, page_start, page_end}`` (summary when set).
    """
    projected: dict[str, Any] = {
        "section_id": row.section_id,
        "level": row.level,
        "title": row.title,
        "page_start": row.page_start,
        "page_end": row.page_end,
    }
    summary = getattr(row, "summary", None)
    if summary:
        projected["summary"] = summary
    return projected


def _ocr_blocks(text: str) -> tuple[Any, ...]:
    """Build line-level blocks from OCR text (no font metadata exists).

    OCR output carries no typography, so every block gets ``font_size=0`` and
    ``is_bold=False``: the typographic header detector correctly finds nothing
    to reason about, while text-driven detectors (numbered clauses, marginal
    notes' shape rules) still see the real line structure of the page.

    Args:
        text: OCR text for one page.

    Returns:
        One :class:`TextBlock`-shaped tuple per non-empty OCR line, in order.
    """
    from ingestion.parser import TextBlock

    blocks: list[Any] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        blocks.append(
            TextBlock(
                text=stripped,
                font_size=0.0,
                font_name="ocr",
                x0=0.0,
                y0=0.0,
                is_bold=False,
            )
        )
    return tuple(blocks)


def _with_ocr_text(parsed: Any, ocr_pages: dict[int, str]) -> Any:
    """Return a copy of the parsed document with OCR text substituted per page.

    Pages the OCR provider did not return keep their original text, so a partially
    scanned document still indexes its native pages. A page whose text is replaced
    also gets its blocks rebuilt from the OCR lines: a scanned page has no text
    layer, so the parser emitted no blocks, and without this rebuild every
    structure detector would see an empty page and the document would always
    degrade to ``fallback_only`` even when the OCR text clearly has structure.

    Args:
        parsed: The parsed document.
        ocr_pages: One-based page number -> OCR text.

    Returns:
        A new parsed document carrying the OCR text.
    """
    import dataclasses as _dc

    pages = tuple(
        _dc.replace(
            page,
            text=ocr_pages[page.number],
            blocks=_ocr_blocks(ocr_pages[page.number]),
        )
        if ocr_pages.get(page.number)
        else page
        for page in parsed.pages
    )
    return _dc.replace(parsed, pages=pages)


def _chunk_point(chunk: Chunk, vector: list[float]) -> dict[str, Any]:
    """Build a Qdrant point dict from a chunk and its embedding.

    The point id is the deterministic ``chunk_id`` so re-upsert is idempotent.
    The payload carries the AGREED CONTRACT keys ``{chunk_id, section_id,
    doc_id, tenant_id, page}`` plus ``text`` - the chunk body is stored with the
    vector so targeted retrieval (FR-006) can ground generation on the exact
    passage it matched without a second round trip to Postgres (which stores
    structure only). This is a purely additive payload change; every existing
    filter and index key is unchanged.

    Args:
        chunk: The section-bounded chunk.
        vector: Its embedding vector.

    Returns:
        A point dict ``{id, vector, payload}``.
    """
    return {
        "id": chunk.chunk_id,
        "vector": vector,
        "payload": {
            "chunk_id": chunk.chunk_id,
            "section_id": chunk.section_id,
            "doc_id": chunk.doc_id,
            "tenant_id": chunk.tenant_id,
            "page": chunk.page,
            "text": chunk.text,
        },
    }


def _title_from_filename(filename: str | None) -> str | None:
    """Derive a human display title from an upload filename.

    ``edge_encrypted.pdf`` becomes ``Edge encrypted``; empty/None yields None so
    the contract keeps an absent title instead of an empty string.
    """
    if not filename:
        return None
    stem = filename.rsplit(".", 1)[0].strip()
    if not stem:
        return None
    words = " ".join(stem.replace("_", " ").replace("-", " ").split())
    return words.capitalize() or None


def ingest_document(
    doc: IngestInput,
    *,
    parser: Parser,
    embedder: Embedder,
    section_store: SectionStore,
    vector_store: VectorStore,
    llm_refiner: LlmRefiner | None = None,
    ocr_provider: OcrProvider | None = None,
    force_ocr: bool = False,
    qa_generator: QaGenerator | None = None,
    qa_store: QaPairStore | None = None,
    qa_pairs_per_section: int = DEFAULT_QA_PER_SECTION,
    progress: Callable[[str, dict[str, Any]], None] | None = None,
    pdf_password: str | None = None,
) -> dict[str, Any]:
    """Ingest a document end-to-end and return the contract result dict.

    Pipeline: hash + dedup -> parse -> TOC (Scenario A/B/C) -> on A/B persist
    sections + section-aware chunk + embed + upsert; on C return
    ``fallback_only=True`` with no persistence. ``no_retention`` skips all
    persistence and retains no bytes while still returning the resolved TOC.

    Args:
        doc: The upload (bytes, tenant, metadata, retention flag).
        parser: Injected PDF parser (Protocol).
        embedder: Injected embedding adapter (Protocol; 1536-dim).
        section_store: Injected Postgres-facing section store (Protocol).
        vector_store: Injected Qdrant-facing vector store (Protocol).
        llm_refiner: Optional Scenario-B header refiner hook.
        ocr_provider: Optional OCR provider used when the PDF is scanned or when
            ``force_ocr`` is set (FR-017).
        force_ocr: Run OCR even when extractable text exists.
        qa_generator: Optional STORY-039 Q&A dataset generator. When wired, every
            persisted document gains per-section generated question/answer pairs
            (Gemini when configured, deterministic offline otherwise) embedded
            into the same vector space so question-style queries retrieve the
            stored answers. None disables the dataset entirely.
        qa_store: Optional durable pair store for the generated dataset.
        qa_pairs_per_section: Maximum pairs generated per section.
        pdf_password: Optional password for password-protected PDFs. Forwarded
            to the parser, which authenticates the document in memory; the
            password is never persisted, logged, or included in any artifact.

    Returns:
        ``{doc_id, toc, section_rows_written, chunks_upserted, fallback_only}``.

    Raises:
        ValueError: When ``tenant_id`` is empty (mandatory IDOR key).
        EmbedderDimensionError: If the embedder returns any vector whose length is
            not ``EMBEDDING_DIM`` (authoritative embed -> upsert boundary guard).
        AssertionError: If chunking produces a cross-section chunk (STORY-011).
    """
    if not doc.tenant_id:
        raise ValueError("tenant_id is mandatory (IDOR isolation key).")
    if not doc.data:
        raise ValueError("Document content is empty; cannot ingest zero-byte file.")

    hash_value = content_hash(doc.data)
    existing = section_store.find_doc_id_by_hash(doc.tenant_id, hash_value)
    generation = 0
    if existing is None and not doc.no_retention:
        # Post-erasure re-ingest: the deterministic id of erased content is
        # permanently tombstoned, so advance to the next generation instead of
        # dead-ending in DOCUMENT_CONFLICT (prodtest finding F2). Optional protocol
        # hook: stores without it (in-memory fakes) report generation 0.
        generation_counter = getattr(section_store, "erasure_generation", None)
        if generation_counter is not None:
            generation = generation_counter(doc.tenant_id, hash_value)
    doc_id = existing or _deterministic_doc_id(doc.tenant_id, hash_value, generation)

    if existing is not None and not doc.no_retention and not getattr(doc, "force_reingest", False):
        _log.info("Skipping re-ingest for pre-existing doc_id=%s tenant=%s", doc_id, doc.tenant_id)
        # Contract: an idempotent re-upload returns the SAME structure as the first
        # ingest. Returning an empty TOC (the previous behaviour) left clients with
        # a 200 and no routable sections.
        loader = getattr(section_store, "load_toc", None)
        if loader is not None:
            rows, total_pages = loader(doc.tenant_id, doc_id)
            return IngestResult(
                doc_id=doc_id,
                toc=[_section_row_to_toc(row) for row in rows],
                total_pages=total_pages,
                pre_existing=True,
            ).as_dict()
        # Fallback for third-party stores without load_toc: re-derive from bytes.
        reparsed = parser.parse(doc.data, pdf_password)
        retoc = extract_toc(reparsed, llm_refiner=llm_refiner)
        return IngestResult(
            doc_id=doc_id,
            toc=_toc_to_dicts(retoc.entries),
            total_pages=reparsed.page_count,
            pre_existing=True,
            fallback_only=retoc.fallback_only,
        ).as_dict()

    parsed = parser.parse(doc.data, pdf_password)
    if parsed.page_count <= 0:
        # A truncated/corrupt file can open in PyMuPDF yet report zero pages.
        # Persisting it would violate sections_page_range_valid (page_end >= 1)
        # and surface as a misleading 503 "store unreachable"; reject it here as
        # the client error it is (prodtest finding F4).
        raise ParseError(
            "Document parses to zero readable pages (file may be truncated or corrupt)"
        )
    # Effective display title: the caller's label wins; otherwise the PDF's own
    # metadata title, so a UI upload without a form field still shows a name in
    # the library instead of a raw doc_id. Encrypted PDFs often carry no readable
    # metadata at all, so the uploaded filename is the last-resort fallback.
    effective_title = (
        doc.title or parsed.metadata_title or _title_from_filename(doc.filename)
    )
    _report(progress, "parse", page_count=parsed.page_count)
    # OCR providers read PDF pages; there is nothing for them to scan in a Word
    # document (its text layer is always present). Asking for OCR explicitly on
    # a non-PDF is a caller error rather than something to skip silently.
    payload_format = sniff_format(doc.data)
    if force_ocr and payload_format != PDF_FORMAT:
        raise ParseError(
            "OCR applies to PDF uploads only: Word documents already carry an "
            "extractable text layer."
        )
    ocr_result = (
        apply_ocr(
            doc.data,
            [page.text for page in parsed.pages],
            ocr_provider,
            force=force_ocr,
            image_counts=[getattr(page, "image_count", 0) for page in parsed.pages],
        )
        if payload_format == PDF_FORMAT
        else None
    )
    if ocr_result is not None:
        parsed = _with_ocr_text(parsed, ocr_result.pages)
    toc = extract_toc(parsed, llm_refiner=llm_refiner)
    toc_dicts = _toc_to_dicts(toc.entries)
    _report(
        progress,
        "toc",
        sections=len(toc.entries),
        fallback_only=toc.fallback_only,
    )

    fallback_only_flag = toc.fallback_only
    section_rows_written = 0
    chunks_upserted = 0
    qa_pairs_generated = 0

    ingest_status = (
        "ephemeral" if doc.no_retention
        else ("fallback_only" if fallback_only_flag else "indexed")
    )

    if not doc.no_retention:
        if fallback_only_flag:
            # Option B: a structureless document still gets ONE synthetic
            # whole-document section, so its chunks land in the vector store and
            # whole-document retrieval can ground answers on it. Without this the
            # vector store held nothing for the document and the answer path could
            # only report that no passage text was retrieved.
            synthetic_id = whole_document_section_id(doc_id)
            synthetic_entry = TocEntry(
                level=1,
                title=WHOLE_DOCUMENT_SECTION_TITLE,
                page_start=1,
                page_end=parsed.page_count,
            )
            pairs = [(
                SectionRow(
                    section_id=synthetic_id,
                    doc_id=doc_id,
                    tenant_id=doc.tenant_id,
                    title=WHOLE_DOCUMENT_SECTION_TITLE,
                    level=1,
                    page_start=1,
                    page_end=parsed.page_count,
                    summary=None,
                ),
                synthetic_entry,
            )]
        else:
            body_texts = _section_texts(parsed, toc.entries)
            pairs = _build_section_rows(
                doc_id,
                doc.tenant_id,
                toc.entries,
                section_texts=body_texts,
                keyword_texts=body_texts,
            )
        # Postgres is committed BEFORE Qdrant upsert so that the document row
        # (including residency_region) is durable before any vectors land in
        # Qdrant. This eliminates the DPDP split-brain window described in
        # issue #205: a crash after the Postgres commit but before the Qdrant
        # upsert leaves Qdrant empty (retriable), whereas the reverse ordering
        # left vectors in Qdrant with a stale GLOBAL residency.
        section_rows_written = section_store.upsert_document_and_replace_sections(
            doc_id=doc_id,
            tenant_id=doc.tenant_id,
            title=effective_title,
            domain=doc.domain,
            total_pages=parsed.page_count,
            content_hash_value=hash_value,
            ingest_status=ingest_status,
            fallback_only=fallback_only_flag,
            rows=[row for row, _ in pairs],
            residency_region=doc.residency_region,
        )
        _report(progress, "sections", sections=section_rows_written)

        # The response TOC mirrors what was PERSISTED (including the summary used
        # by the router), so clients see the same structure the router will see.
        toc_dicts = [_section_row_to_toc(row) for row, _ in pairs]
        sections = [(row.section_id, entry) for row, entry in pairs]
        chunks = chunk_document(parsed, sections, doc_id, doc.tenant_id)

        if chunks:
            texts = [chunk.text for chunk in chunks]
            _report(progress, "embedding", chunks=len(chunks))
            all_vectors: list[list[float]] = []
            for _i in range(0, len(texts), _EMBED_BATCH_SIZE):
                all_vectors.extend(embedder.embed(texts[_i:_i + _EMBED_BATCH_SIZE]))
            vectors = _validate_embed_dimension(all_vectors)
            points = [
                _chunk_point(chunk, vector)
                for chunk, vector in zip(chunks, vectors, strict=True)
            ]
            try:
                chunks_upserted = vector_store.upsert_points(points)
                _report(progress, "indexing", chunks=chunks_upserted)
            except Exception:
                # Compensating rollback: Postgres is already committed, but
                # Qdrant upsert failed. Attempt to remove any partially-written
                # points so Qdrant stays consistent with Postgres (issue #208).
                # This is best-effort; a subsequent re-ingest will re-upsert
                # idempotently via deterministic point ids.
                try:
                    if hasattr(vector_store, "delete_points_for_doc"):
                        vector_store.delete_points_for_doc(doc_id)
                except Exception as _rollback_exc:
                    _log.warning(
                        "Qdrant compensating rollback failed for doc_id=%s: %s",
                        doc_id,
                        _rollback_exc,
                    )
                raise

        # STORY-039: generate the self-study Q&A dataset over the persisted
        # sections. Runs only after the chunk upsert succeeded; any failure inside
        # build_qa_dataset is contained there so the ingest itself never fails
        # because of the enrichment.
        qa_pairs_generated = 0
        if qa_generator is not None:
            if fallback_only_flag:
                qa_sections = [(
                    whole_document_section_id(doc_id),
                    WHOLE_DOCUMENT_SECTION_TITLE,
                    1,
                    " ".join(page.text for page in parsed.pages),
                )]
            else:
                qa_sections = [
                    (
                        row.section_id,
                        entry.title,
                        entry.page_start,
                        body_texts[ordinal] if ordinal < len(body_texts) else "",
                    )
                    for ordinal, (row, entry) in enumerate(pairs)
                ]
            qa_pairs_generated = build_qa_dataset(
                doc_id=doc_id,
                tenant_id=doc.tenant_id,
                sections=qa_sections,
                generator=qa_generator,
                embedder=embedder,
                vector_store=vector_store,
                qa_store=qa_store,
                pairs_per_section=qa_pairs_per_section,
            )
            _report(progress, "qa_dataset", pairs=qa_pairs_generated)
    else:
        if existing is not None and doc.no_retention:
            # Fix #165: skip upsert for no_retention duplicates to avoid overwriting
            # the existing document's residency_region (DPDP FR-028).
            _log.info(
                "Skipping upsert_document for no_retention duplicate doc_id=%s: "
                "preserving existing residency_region.",
                doc_id,
            )
        elif existing is not None and fallback_only_flag and not doc.no_retention:
            _log.warning(
                "Skipping ingest_status downgrade for doc_id=%s: "
                "preserving existing indexed status over transient fallback_only.",
                doc_id,
            )
            section_store.upsert_document(
                doc_id=doc_id,
                tenant_id=doc.tenant_id,
                title=doc.title,
                domain=doc.domain,
                total_pages=parsed.page_count,
                content_hash_value=hash_value,
                ingest_status="indexed",
                fallback_only=False,
                residency_region=doc.residency_region,
            )
        else:
            section_store.upsert_document(
                doc_id=doc_id,
                tenant_id=doc.tenant_id,
                title=effective_title,
                domain=doc.domain,
                total_pages=parsed.page_count,
                content_hash_value=None if doc.no_retention else hash_value,
                ingest_status=ingest_status,
                fallback_only=fallback_only_flag,
                residency_region=doc.residency_region,
            )

    result_dict = IngestResult(
        doc_id=doc_id,
        toc=toc_dicts,
        section_rows_written=section_rows_written,
        chunks_upserted=chunks_upserted,
        qa_pairs_generated=qa_pairs_generated,
        fallback_only=fallback_only_flag,
        total_pages=parsed.page_count,
        pre_existing=existing is not None,
        title=effective_title,
    ).as_dict()
    _report(progress, "done", doc_id=doc_id, qa_pairs=qa_pairs_generated)
    return result_dict
