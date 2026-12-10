"""Hybrid retrieval: dense (vector) + lexical (BM25) fusion with reranking.

This is the FR-006 / FR-013 retrieval engine. One query runs through:

1. **Dense retrieval** — ANN search in Qdrant, filtered by ``tenant_id`` + the
   router-selected ``section_id`` set (the IDOR + scope guard). Semantic matching
   catches paraphrases.
2. **Lexical retrieval** — BM25 over the same document's chunk text (built from
   the vector payload, cached per document). Exact identifiers, amounts and clause
   numbers survive here even when a dense embedding smooths them away.
3. **Fusion** — reciprocal rank fusion (default, scale-free) or weighted
   normalised score fusion (RRF_K / weights from :mod:`retrieval.fusion`).
4. **Reranking (optional)** — feature reranker with MMR diversification, or Cohere
   Rerank-3 when configured (FR-016).
5. **Pseudo-relevance feedback (optional)** — one extra retrieval pass using terms
   mined from the first pass's evidence (FR-015, Rocchio/PRF).

Every step degrades safely: no vector store → lexical only; empty BgeM3/vocabulary
→ no expansion; reranker failure → pre-rerank order. A retrieval failure never
propagates into the answer path (NFR-013).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from retrieval.fusion import reciprocal_rank_fusion, weighted_score_fusion
from retrieval.lexical import BM25Index, LexicalIndexCache, tokenize
from retrieval.query import TocQueryRewriter, pseudo_relevance_expansion
from retrieval.rerank import FeatureReranker, Reranker
from router.local_llm import SINGLE_TERM_EVIDENCE_PENALTY

from backend.app.api.interfaces import DependencyUnavailable, RetrievedPassage
from ingestion.embedder import Embedder

_logger = logging.getLogger(__name__)

DEFAULT_CANDIDATE_LIMIT = 24
"""Candidates fetched per retriever before fusion (recall headroom for reranking)."""

_LOCAL_VEC_CACHE_MAX_VECTORS = 60000
"""Vector budget for the local-mode per-document dense-search cache.

60000 vectors x 1536 dims x float32 is ~350 MB; enough to hold the largest
single document ingested in local mode while bounding memory on repeated
queries. Embedded Qdrant is a development mode only - production runs Qdrant
server, which uses real ANN indexes and never touches this cache.
"""


@dataclass(frozen=True)
class RetrievalDiagnostics:
    """Explainability record for one retrieval (NFR-011).

    Attributes:
        hybrid: True when both dense and lexical retrieval contributed.
        dense_candidates: Number of dense hits before fusion.
        lexical_candidates: Number of BM25 hits before fusion.
        fused_candidates: Number of unique chunks after fusion.
        returned: Passages returned to the caller.
        fusion: Fusion strategy used.
        rerank_applied: True when a reranker re-ordered the candidates.
        query_strategy: Query-rewrite strategy name.
        expansions: Terms appended by rewriting/PRF.
        prf_applied: True when a pseudo-relevance-feedback pass ran.
        latency_ms: Wall-clock retrieval time.
    """

    hybrid: bool = False
    dense_candidates: int = 0
    lexical_candidates: int = 0
    fused_candidates: int = 0
    returned: int = 0
    fusion: str = "none"
    rerank_applied: bool = False
    query_strategy: str = "none"
    expansions: tuple[str, ...] = field(default_factory=tuple)
    prf_applied: bool = False
    latency_ms: int = 0

    def as_dict(self) -> dict[str, Any]:
        """Serialise for the API/observability surfaces."""
        return {
            "hybrid": self.hybrid,
            "dense_candidates": self.dense_candidates,
            "lexical_candidates": self.lexical_candidates,
            "fused_candidates": self.fused_candidates,
            "returned": self.returned,
            "fusion": self.fusion,
            "rerank_applied": self.rerank_applied,
            "query_strategy": self.query_strategy,
            "expansions": list(self.expansions),
            "prf_applied": self.prf_applied,
            "latency_ms": self.latency_ms,
        }


def _passage_text(payload: dict[str, Any]) -> str | None:
    """Return the document content a retrieved point may be quoted for.

    The collection holds two kinds of points: document chunks, whose ``text`` is
    source content, and generated Q&A points, whose ``text`` is the generated
    QUESTION used as a retrieval key. A generated answer must quote the document,
    so a Q&A point contributes its stored answer instead - never the question,
    which would make the reply cite the quiz rather than the source.

    Args:
        payload: The point payload.

    Returns:
        The quotable text, or None when the point carries none.
    """
    candidate = payload.get("text")
    if payload.get("kind") == "qa_pair":
        answer = payload.get("answer")
        if isinstance(answer, str) and answer.strip():
            return answer
        return None
    if isinstance(candidate, str) and candidate.strip():
        return candidate
    return None


class HybridRetriever:
    """Dense + lexical hybrid retriever with fusion and optional reranking."""

    def __init__(
        self,
        embedder: Embedder,
        client: object | None = None,
        url: str | None = None,
        local_path: str | None = None,
        *,
        reranker: Reranker | None = None,
        lexical_cache: LexicalIndexCache | None = None,
        fusion: str = "rrf",
        candidate_limit: int = DEFAULT_CANDIDATE_LIMIT,
        enable_lexical: bool = True,
        enable_prf: bool = True,
        rrf_k: int = 60,
    ) -> None:
        """Initialize the hybrid retriever.

        Args:
            embedder: Object exposing ``embed(texts) -> list[list[float]]``; must be
                the same adapter used at ingest time so vectors share a space.
            client: Optional pre-built Qdrant client.
            url: Explicit Qdrant endpoint from settings.
            local_path: Explicit embedded-Qdrant directory from settings.
            reranker: Reranker applied when a request asks for reranking.
            lexical_cache: Cache for per-document BM25 indexes.
            fusion: ``"rrf"`` (default) or ``"weighted"``.
            candidate_limit: Candidates fetched per retriever before fusion.
            enable_lexical: Set False to run dense-only (A/B comparison, NFR-003).
            enable_prf: Set False to disable the pseudo-relevance-feedback pass.
            rrf_k: RRF smoothing constant.
        """
        self._embedder = embedder
        self._client = client
        self._url = url
        self._local_path = local_path
        self._reranker: Reranker = reranker or FeatureReranker()
        self._cache = lexical_cache or LexicalIndexCache()
        # Local-mode dense-search fast path (prodtest finding F6).
        # Embedded Qdrant computes vector distances over EVERY point in the
        # collection before applying the scope filter, so one dense search on a
        # multi-document local collection costs a full O(N x dim) matmul
        # (~200-300 ms at 36k points) and dominated rerank/answer latency. In
        # local mode we instead cache each document's vectors once and score the
        # scoped subset with numpy. Server mode (production default) is untouched.
        self._vec_cache: dict[tuple[str, str], tuple[list[str], Any, dict[str, str]]] = {}
        self._vec_cache_order: list[tuple[str, str]] = []
        self._vec_cache_vectors = 0
        self._vec_cache_lock = threading.Lock()
        self._fusion = fusion
        self._candidate_limit = candidate_limit
        self._enable_lexical = enable_lexical
        self._enable_prf = enable_prf
        self._rrf_k = rrf_k
        self._rewriter = TocQueryRewriter()
        self._client_lock = __import__("threading").Lock()
        self.last_diagnostics = RetrievalDiagnostics()

    # ------------------------------------------------------------------ qdrant
    def _ensure_client(self) -> object:
        """Lazily build the Qdrant client (thread-safe).

        Returns:
            The Qdrant client.
        """
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    from db.qdrant_bootstrap import get_client

                    self._client = get_client(self._url, self._local_path)
        return self._client

    @staticmethod
    def _scope_filter(
        tenant_id: str, section_ids: list[str], doc_ids: list[str]
    ) -> object | None:
        """Build the mandatory tenant + scope filter (IDOR guard, OAQ-5).

        Args:
            tenant_id: Caller tenant (never optional).
            section_ids: Router-selected sections.
            doc_ids: Requested documents (fallback scope when no section routed).

        Returns:
            A Qdrant filter, or None when there is no safe scope.
        """
        from qdrant_client import models as qm

        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is mandatory and must not be blank (IDOR guard).")
        must: list[qm.Condition] = [
            qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=tenant_id))
        ]
        if section_ids:
            must.append(
                qm.FieldCondition(
                    key="section_id", match=qm.MatchAny(any=list(section_ids))
                )
            )
            # ALSO scope by document when the caller named its documents: the
            # routed sections always belong to them, so this is semantically a
            # no-op for results, but it lets the embedded-Qdrant fast path (and
            # any engine that pre-filters) skip unrelated documents entirely.
            if doc_ids:
                must.append(
                    qm.FieldCondition(
                        key="doc_id", match=qm.MatchAny(any=list(doc_ids))
                    )
                )
        elif doc_ids:
            must.append(
                qm.FieldCondition(key="doc_id", match=qm.MatchAny(any=list(doc_ids)))
            )
        else:
            return None
        return qm.Filter(must=must)

    def _dense_search(
        self, query: str, query_filter: object, limit: int
    ) -> list[RetrievedPassage]:
        """Run the dense ANN search.

        Args:
            query: Query text to embed.
            query_filter: Mandatory tenant+scope filter.
            limit: Maximum hits.

        Returns:
            Dense passages ordered by descending similarity.

        Raises:
            DependencyUnavailable: When Qdrant cannot be reached.
        """
        from db.qdrant_bootstrap import COLLECTION_NAME

        vector = self._embedder.embed([query])[0]
        client = self._ensure_client()
        # get_client() returns the QdrantClient facade; the embedded local engine
        # lives on its ``_client`` attribute.
        inner = getattr(client, "_client", None)
        engine = inner if inner is not None else client
        if type(engine).__module__.startswith("qdrant_client.local"):
            try:
                return self._dense_search_local(vector, query_filter, limit, engine)
            except Exception:  # noqa: BLE001 - fast path is an optimization only
                _logger.warning(
                    "local dense fast path failed; falling back to the client query",
                    exc_info=True,
                )
        try:
            if hasattr(client, "query_points"):
                response = client.query_points(
                    collection_name=COLLECTION_NAME,
                    query=vector,
                    query_filter=query_filter,
                    limit=limit,
                    with_payload=True,
                )
                hits = list(getattr(response, "points", []) or [])
            else:  # pragma: no cover - legacy client API
                hits = list(
                    client.search(  # type: ignore[attr-defined]
                        collection_name=COLLECTION_NAME,
                        query_vector=vector,
                        query_filter=query_filter,
                        limit=limit,
                        with_payload=True,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - normalized to the port's error type
            raise DependencyUnavailable(
                f"vector store unreachable: {type(exc).__name__}"
            ) from exc

        passages: list[RetrievedPassage] = []
        for hit in hits:
            payload = dict(getattr(hit, "payload", None) or {})
            text = _passage_text(payload)
            if text is None:
                continue
            passages.append(
                RetrievedPassage(
                    chunk_id=str(payload.get("chunk_id", getattr(hit, "id", ""))),
                    section_id=str(payload.get("section_id", "")),
                    doc_id=str(payload.get("doc_id", "")),
                    page=int(payload.get("page", 0) or 0),
                    text=text,
                    score=float(getattr(hit, "score", 0.0) or 0.0),
                )
            )
        return passages

    def _dense_search_local(
        self, vector: list[float], query_filter: object, limit: int, engine: object
    ) -> list[RetrievedPassage]:
        """Dense search against embedded Qdrant without the full-collection matmul.

        Parses the scope filter, scores only the scoped documents' cached vectors
        with numpy cosine, and returns the same passages the server path would.
        Falls back to the client path on any surprise (never changes results
        semantics, only latency).
        """
        import numpy as np

        tenant_id = ""
        doc_ids: list[str] = []
        section_ids: list[str] = []
        try:
            for cond in getattr(query_filter, "must", None) or []:
                key = getattr(cond, "key", "")
                match = getattr(cond, "match", None)
                if key == "tenant_id":
                    tenant_id = str(getattr(match, "value", ""))
                elif key == "doc_id":
                    doc_ids = list(getattr(match, "any", None) or [])
                elif key == "section_id":
                    section_ids = list(getattr(match, "any", None) or [])
        except Exception:  # noqa: BLE001 - unexpected filter shape: use the client
            doc_ids = []
        if not tenant_id or not doc_ids:
            raise DependencyUnavailable(
                "local dense search requires a tenant+document scope filter"
            )

        query_vec: Any = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(query_vec)) or 1.0
        query_vec = query_vec / norm

        scored: list[tuple[float, str, dict[str, Any]]] = []
        for doc_id in doc_ids:
            ids, matrix, sections = self._local_vectors_for(tenant_id, doc_id, engine)
            if matrix is None or len(ids) == 0:
                continue
            sims = matrix @ query_vec
            order = np.argsort(-sims)[: max(limit * 4, limit)]
            for idx in order:
                pid = ids[idx]
                if section_ids and sections.get(pid) not in section_ids:
                    continue
                payload = self._local_payload(engine, pid)
                if payload is None:
                    continue
                scored.append((float(sims[idx]), pid, payload))
        scored.sort(key=lambda item: -item[0])

        passages: list[RetrievedPassage] = []
        for score, _pid, payload in scored[:limit]:
            text = _passage_text(payload)
            if text is None:
                continue
            passages.append(
                RetrievedPassage(
                    chunk_id=str(payload.get("chunk_id", _pid)),
                    section_id=str(payload.get("section_id", "")),
                    doc_id=str(payload.get("doc_id", "")),
                    page=int(payload.get("page", 0) or 0),
                    text=text,
                    score=float(score),
                )
            )
        return passages

    def _local_vectors_for(
        self, tenant_id: str, doc_id: str, engine: object
    ) -> tuple[list[str], Any, dict[str, str]]:
        """Return (point_ids, row-normalised float32 matrix, section_id per point).

        Cached per (tenant, doc) with an LRU bound on total cached vectors so a
        large corpus cannot grow the cache without limit.
        """
        import numpy as np
        from db.qdrant_bootstrap import COLLECTION_NAME
        from qdrant_client import models as qm

        with self._vec_cache_lock:
            cached = self._vec_cache.get((tenant_id, doc_id))
            if cached is not None:
                return cached
        ids: list[str] = []
        rows: list[list[float]] = []
        sections: dict[str, str] = {}
        offset = None
        scope = qm.Filter(
            must=[
                qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=tenant_id)),
                qm.FieldCondition(key="doc_id", match=qm.MatchValue(value=doc_id)),
            ]
        )
        while True:
            points, offset = engine.scroll(  # type: ignore[attr-defined]
                collection_name=COLLECTION_NAME,
                scroll_filter=scope,
                limit=256,
                offset=offset,
                with_payload=True,
                with_vectors=True,
            )
            for point in points:
                vec = getattr(point, "vector", None)
                if vec is None:
                    continue
                if isinstance(vec, dict):
                    vec = vec.get("") or next(iter(vec.values()), None)
                if vec is None:
                    continue
                pid = str(getattr(point, "id", ""))
                ids.append(pid)
                rows.append([float(x) for x in vec])
                payload = dict(getattr(point, "payload", None) or {})
                sections[pid] = str(payload.get("section_id", ""))
            if offset is None:
                break
        if not ids:
            entry: tuple[list[str], Any, dict[str, str]] = ([], None, {})
        else:
            matrix: Any = np.asarray(rows, dtype=np.float32)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            norms[norms == 0.0] = 1.0
            matrix = matrix / norms
            entry = (ids, matrix, sections)
        with self._vec_cache_lock:
            # evict LRU entries when the vector budget would be exceeded
            budget = _LOCAL_VEC_CACHE_MAX_VECTORS
            while (
                self._vec_cache_vectors + len(ids) > budget
                and self._vec_cache_order
            ):
                oldest = self._vec_cache_order.pop(0)
                old = self._vec_cache.pop(oldest, None)
                if old is not None and old[1] is not None:
                    self._vec_cache_vectors -= len(old[0])
            self._vec_cache[(tenant_id, doc_id)] = entry
            self._vec_cache_order.append((tenant_id, doc_id))
            self._vec_cache_vectors += len(ids)
        return entry

    def _local_payload(self, engine: object, point_id: str) -> dict[str, Any] | None:
        """Fetch one point's payload by id (local mode; cache misses only)."""
        from db.qdrant_bootstrap import COLLECTION_NAME

        try:
            points = engine.retrieve(  # type: ignore[attr-defined]
                collection_name=COLLECTION_NAME,
                ids=[point_id],
                with_payload=True,
                with_vectors=False,
            )
        except Exception:  # noqa: BLE001
            return None
        if not points:
            return None
        return dict(getattr(points[0], "payload", None) or {})

    def _document_chunks(self, tenant_id: str, doc_ids: list[str]) -> list[dict[str, Any]]:
        """Scroll every chunk of the requested documents (payload only).

        Args:
            tenant_id: Caller tenant (isolation key).
            doc_ids: Documents to load.

        Returns:
            Raw chunk payloads (``chunk_id``/``section_id``/``page``/``text``).
        """
        from db.qdrant_bootstrap import COLLECTION_NAME
        from qdrant_client import models as qm

        if not doc_ids:
            return []
        client = self._ensure_client()
        scroll_filter = qm.Filter(
            must=[
                qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=tenant_id)),
                qm.FieldCondition(key="doc_id", match=qm.MatchAny(any=list(doc_ids))),
            ]
        )
        chunks: list[dict[str, Any]] = []
        offset = None
        try:
            while True:
                points, offset = client.scroll(  # type: ignore[attr-defined]
                    collection_name=COLLECTION_NAME,
                    scroll_filter=scroll_filter,
                    limit=256,
                    offset=offset,
                    with_payload=True,
                    with_vectors=False,
                )
                for point in points:
                    payload = dict(getattr(point, "payload", None) or {})
                    if payload.get("kind") == "qa_pair":
                        # The collection also holds the generated study items;
                        # their text is the generated QUESTION, which is an index
                        # over the document, not document content. Indexing it
                        # lexically made answers quote quiz questions back at the
                        # reader instead of the source.
                        continue
                    if isinstance(payload.get("text"), str) and payload["text"].strip():
                        chunks.append(payload)
                if offset is None:
                    break
        except Exception as exc:  # noqa: BLE001 - lexical half degrades to dense-only
            _logger.warning(
                "lexical index build failed; falling back to dense-only retrieval",
                exc_info=True,
                extra={"tenant_id": tenant_id, "error": type(exc).__name__},
            )
            return []
        return chunks

    def _lexical_index(self, tenant_id: str, doc_ids: list[str]) -> BM25Index | None:
        """Return (and cache) the BM25 index for the requested documents.

        Args:
            tenant_id: Caller tenant.
            doc_ids: Documents in scope.

        Returns:
            The index, or None when no chunk text is available.
        """
        cached_parts: list[BM25Index] = []
        missing: list[str] = []
        for doc_id in doc_ids:
            cached = self._cache.get(tenant_id, doc_id)
            if cached is None:
                missing.append(doc_id)
            else:
                cached_parts.append(cached)
        if missing:
            chunks = self._document_chunks(tenant_id, missing)
            grouped: dict[str, list[dict[str, Any]]] = {}
            for chunk in chunks:
                grouped.setdefault(str(chunk.get("doc_id", "")), []).append(chunk)
            for doc_id in missing:
                index = BM25Index.from_chunks(grouped.get(doc_id, []))
                self._cache.put(tenant_id, doc_id, index)
                if index.size:
                    cached_parts.append(index)
        if not cached_parts:
            return None
        if len(cached_parts) == 1:
            return cached_parts[0]
        # Multi-document retrieval: score each index and merge in the retriever.
        return None

    def _lexical_hits(
        self,
        tenant_id: str,
        query: str,
        doc_ids: list[str],
        limit: int,
        section_ids: list[str] | None = None,
    ) -> list[RetrievedPassage]:
        """Score the BM25 index(es) and return the best IN-SCOPE lexical passages.

        BM25 is built over the whole document, so without a section filter it
        returns chunks from sections the router excluded. Those chunks are then
        dropped when the answer joins passages back onto its routed sections - but
        only after they have consumed the ``top_k`` budget, so on a real query the
        in-scope evidence could be crowded out entirely and the answer degraded to
        "no passage text was available". Filtering here keeps the routed scope
        authoritative for the lexical half too (FR-006).

        Args:
            tenant_id: Caller tenant.
            query: Query text.
            doc_ids: Documents in scope.
            limit: Maximum hits.
            section_ids: Routed section scope; ``None`` means no section filter
                (used by section-level scoring, which deliberately spans the whole
                document).

        Returns:
            Lexical passages ordered by descending BM25 score.
        """
        terms = tokenize(query)
        allowed = set(section_ids) if section_ids else None
        hits: list[RetrievedPassage] = []
        for doc_id in doc_ids:
            index = self._cache.get(tenant_id, doc_id)
            if index is None:
                chunks = self._document_chunks(tenant_id, [doc_id])
                index = BM25Index.from_chunks(chunks)
                self._cache.put(tenant_id, doc_id, index)
            if not index.size:
                continue
            for lexical_hit in index.score(terms):
                if allowed is not None and lexical_hit.section_id not in allowed:
                    continue
                hits.append(
                    RetrievedPassage(
                        chunk_id=lexical_hit.chunk_id,
                        section_id=lexical_hit.section_id,
                        doc_id=doc_id,
                        page=lexical_hit.page,
                        text=lexical_hit.text,
                        score=lexical_hit.score,
                    )
                )
                if len(hits) >= limit:
                    break
        hits.sort(key=lambda passage: (-passage.score, passage.chunk_id))
        return hits[:limit]

    def section_scores(
        self, tenant_id: str, doc_id: str, query: str
    ) -> dict[str, float]:
        """Return a normalised BM25 evidence score per section for one document.

        This is the lexical half of FR-013 applied *inside routing*: each section is
        scored over its real chunk text, so a query whose vocabulary only appears
        deep in a body (``"two formulations"``) can still route. Scores are
        normalised by the best section so they are comparable with the router's own
        confidences and can be fused (:mod:`backend.app.adapters.router`).

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: Target document.
            query: The user query.

        Returns:
            Section id -> evidence score in [0, 1]; empty when no evidence exists.
        """
        terms = tokenize(query)
        if not terms:
            return {}
        index = self._cache.get(tenant_id, doc_id)
        if index is None:
            chunks = self._document_chunks(tenant_id, [doc_id])
            index = BM25Index.from_chunks(chunks)
            self._cache.put(tenant_id, doc_id, index)
        if not index.size:
            return {}
        hits = index.score(terms)
        if not hits:
            return {}
        best: dict[str, float] = {}
        for hit in hits:
            best[hit.section_id] = max(best.get(hit.section_id, 0.0), hit.score)
        top = max(best.values()) or 1.0
        normalised = {
            section_id: round(score / top, 4) for section_id, score in best.items()
        }
        # Single-term evidence is noise, not routing evidence (prodtest finding #4):
        # with >= 2 query terms, a section whose ENTIRE match is one query term
        # (e.g. "quantum" appearing once in a 9 000-page statute) must not clear
        # the evidence floor in FR-013 fusion and override the router's fallback.
        # Damp AFTER normalisation so an all-noise match set yields no promotable
        # section and the router's graceful degradation survives. Sections matching
        # 2+ terms and single-term queries are unaffected.
        if len(set(terms)) >= 2:
            # Distinct query TERMS matching the section (a term appearing in many
            # chunks of one section is still a single term of evidence).
            matched_sections: dict[str, int] = {}
            for term in dict.fromkeys(terms):
                for section_id in {hit.section_id for hit in index.score([term])}:
                    matched_sections[section_id] = matched_sections.get(section_id, 0) + 1
            for section_id in best:
                if matched_sections.get(section_id, 0) <= 1:
                    normalised[section_id] = round(
                        normalised.get(section_id, 0.0) * SINGLE_TERM_EVIDENCE_PENALTY, 4
                    )
        return normalised

    def warm(self, tenant_id: str, doc_id: str) -> bool:
        """Precompute and cache a document's BM25 index (post-ingest warm-up).

        The first query against a document pays the O(total tokens) index-build
        cost (a Qdrant scroll + tokenisation). Doing it once at ingest time keeps
        the steady-state routing path inside NFR-001's budget instead of making
        the first user query absorb the build.

        Args:
            tenant_id: Owning tenant (isolation key).
            doc_id: The freshly ingested document.

        Returns:
            True when an index is now cached for the document.
        """
        try:
            if self._cache.get(tenant_id, doc_id) is not None:
                return True
            chunks = self._document_chunks(tenant_id, [doc_id])
            index = BM25Index.from_chunks(chunks)
            self._cache.put(tenant_id, doc_id, index)
            return index.size > 0
        except Exception:  # noqa: BLE001 - warm-up must never fail an ingest
            _logger.warning(
                "BM25 warm-up failed; the first query will build the index",
                exc_info=True,
                extra={"doc_id": doc_id},
            )
            return False

    # ---------------------------------------------------------------- retrieve
    def retrieve_with_diagnostics(
        self,
        *,
        tenant_id: str,
        query: str,
        section_ids: list[str],
        doc_ids: list[str],
        top_k: int = 6,
        rerank: bool = False,
        section_titles: dict[str, str] | None = None,
    ) -> tuple[list[RetrievedPassage], RetrievalDiagnostics]:
        """Retrieve passages and return the explainability record.

        Args:
            tenant_id: Caller tenant (IDOR guard).
            query: The user's question (rewritten internally).
            section_ids: Router-selected sections (the retrieval scope).
            doc_ids: Requested documents (fallback scope).
            top_k: Passages to return.
            rerank: Apply the configured reranker (FR-016).
            section_titles: Section id -> title, used by reranking signals.

        Returns:
            ``(passages, diagnostics)``; passages are empty when there is no safe
            scope or nothing matched.

        Raises:
            ValueError: When ``tenant_id`` is blank.
            DependencyUnavailable: When the vector store is unreachable.
        """
        started = time.perf_counter()
        query_filter = self._scope_filter(tenant_id, section_ids, doc_ids)
        if query_filter is None or top_k <= 0:
            self.last_diagnostics = RetrievalDiagnostics(latency_ms=0)
            return [], self.last_diagnostics

        rewrite = self._rewriter.rewrite(
            query, list((section_titles or {}).values())
        )

        dense = self._dense_search(rewrite.expanded, query_filter, self._candidate_limit)
        lexical: list[RetrievedPassage] = []
        if self._enable_lexical:
            lexical = self._lexical_hits(
                tenant_id,
                rewrite.expanded,
                doc_ids,
                self._candidate_limit,
                section_ids=section_ids,
            )

        by_id: dict[str, RetrievedPassage] = {}
        for passage in dense + lexical:
            by_id.setdefault(passage.chunk_id, passage)

        fusion = "none"
        if dense and lexical:
            if self._fusion == "weighted":
                fused = weighted_score_fusion(
                    {
                        "dense": {p.chunk_id: p.score for p in dense},
                        "lexical": {p.chunk_id: p.score for p in lexical},
                    },
                    {"dense": 0.5, "lexical": 0.5},
                )
                fusion = "weighted"
            else:
                fused = reciprocal_rank_fusion(
                    {
                        "dense": [p.chunk_id for p in dense],
                        "lexical": [p.chunk_id for p in lexical],
                    },
                    k=self._rrf_k,
                )
                fusion = "rrf"
            fused_ids = [chunk_id for chunk_id, _ in fused]
        elif dense:
            fused_ids = [p.chunk_id for p in dense]
            fusion = "dense_only"
        else:
            fused_ids = [p.chunk_id for p in lexical]
            fusion = "lexical_only"

        fused_passages = [by_id[chunk_id] for chunk_id in fused_ids if chunk_id in by_id]

        # PRF (FR-015): one extra pass using terms mined from the first evidence set.
        prf_applied = False
        expansions = list(rewrite.expansions)
        if self._enable_prf and fused_passages and len(tokenize(rewrite.expanded)) <= 6:
            terms, _reasons = pseudo_relevance_expansion(
                rewrite.expanded, [p.text for p in fused_passages[:5]]
            )
            if terms:
                prf_query = rewrite.expanded + " " + " ".join(terms)
                extra_dense = self._dense_search(prf_query, query_filter, top_k)
                extra_ids = [p.chunk_id for p in extra_dense]
                for passage in extra_dense:
                    by_id.setdefault(passage.chunk_id, passage)
                seen = {p.chunk_id for p in fused_passages}
                fused_passages.extend(
                    by_id[chunk_id]
                    for chunk_id in extra_ids
                    if chunk_id in by_id and chunk_id not in seen
                )
                expansions.extend(terms)
                prf_applied = True

        rerank_applied = False
        if rerank and fused_passages:
            fused_passages = self._reranker.rerank(
                rewrite.expanded,
                fused_passages,
                top_k,
                section_titles=section_titles,
            )
            rerank_applied = True

        selected = _diversify_by_section(fused_passages, top_k)
        diagnostics = RetrievalDiagnostics(
            hybrid=bool(dense and lexical),
            dense_candidates=len(dense),
            lexical_candidates=len(lexical),
            fused_candidates=len(by_id),
            returned=len(selected),
            fusion=fusion,
            rerank_applied=rerank_applied,
            query_strategy=rewrite.strategy,
            expansions=tuple(expansions),
            prf_applied=prf_applied,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        self.last_diagnostics = diagnostics
        return selected, diagnostics


    def retrieve(
        self,
        *,
        tenant_id: str,
        query: str,
        section_ids: list[str],
        doc_ids: list[str],
        top_k: int = 6,
        rerank: bool = False,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Retrieve passages inside the routed scope (Retriever protocol).

        Args:
            tenant_id: Caller tenant (IDOR guard).
            query: The user's question.
            section_ids: Router-selected sections.
            doc_ids: Requested documents (fallback scope).
            top_k: Passages to return.
            rerank: Apply the configured reranker.
            section_titles: Section id -> title map.

        Returns:
            The best passages (empty when no safe scope exists).
        """
        passages, _diagnostics = self.retrieve_with_diagnostics(
            tenant_id=tenant_id,
            query=query,
            section_ids=section_ids,
            doc_ids=doc_ids,
            top_k=top_k,
            rerank=rerank,
            section_titles=section_titles,
        )
        return passages

def _diversify_by_section(
    passages: list[RetrievedPassage], top_k: int
) -> list[RetrievedPassage]:
    """Pick the final evidence set with at least one passage per section, then fill.

    Taking the global top-k handed all (or nearly all) slots to whichever routed
    section scored highest, so a question that the router had scoped correctly still
    came back with no evidence from two of its three sections - and the answer then
    missed the fact that lives there. Round-robin across sections guarantees the
    scope is actually used; the remaining slots are filled in score order, so a
    strong section still contributes more than a weak one.

    Args:
        passages: Fused (already ordered) candidates.
        top_k: Maximum passages to return.

    Returns:
        At most ``top_k`` passages, one per section first, then by score.
    """
    if top_k <= 0 or not passages:
        return []
    buckets: dict[str, list[RetrievedPassage]] = {}
    for passage in passages:
        buckets.setdefault(passage.section_id, []).append(passage)
    selected: list[RetrievedPassage] = []
    while len(selected) < top_k and any(buckets.values()):
        for section_id in list(buckets):
            bucket = buckets[section_id]
            if not bucket:
                continue
            selected.append(bucket.pop(0))
            if len(selected) >= top_k:
                break
    return selected
