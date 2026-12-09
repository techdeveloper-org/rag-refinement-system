"""Dependency providers for the API collaborators.

These FastAPI dependency callables return the live :class:`DocumentStore`,
:class:`Router`, :class:`Ingestor`, and :class:`GenerationLLM` adapters in
production. Each provider constructs a thin adapter (``backend.app.adapters``)
that binds the backend service-boundary Protocols to the real ``router`` /
``ingestion`` / ``db`` modules and the Anthropic generation client - the live
composition root. Adapters are built once per process and cached so the heavy
collaborators (the SQLAlchemy engine, the pipeline collaborators) are created
lazily on first request rather than at import time.

The test suite continues to override each provider with a fake via
``app.dependency_overrides`` so the HTTP contract is exercised in isolation; the
fakes satisfy the same Protocols these adapters implement.

All singleton builders share a single ``_singleton_lock`` (issue #222). Using
separate locks per singleton created a deadlock window: ``_router_singleton``
held ``_router_lock`` while calling ``_document_store_singleton()``, which
attempted to acquire ``_document_store_lock``. The single lock eliminates this
without loss of concurrency, since singletons are only built once on cold start.
"""

from __future__ import annotations

import functools
import logging
import os
import threading

from router.llm import RouterLLM

from backend.app.adapters.stores import QuizSessionStore
from backend.app.api.interfaces import (
    DocumentStore,
    GenerationLLM,
    Ingestor,
    Retriever,
    Router,
)
from backend.app.errors import service_unavailable
from backend.app.settings import get_settings
from ingestion.embedder import Embedder
from ingestion.qa_dataset import QaQueryStore

logger = logging.getLogger(__name__)

_singleton_lock = threading.RLock()
"""Single re-entrant process-wide lock for all singleton builders (issue #222).

An RLock allows the same thread to call nested singleton builders without
deadlocking (e.g. ``_router_singleton`` calls ``_document_store_singleton``
while already holding the lock).
"""

_document_store_cache: DocumentStore | None = None


def _document_store_singleton() -> DocumentStore:
    """Build the process-wide SQLAlchemy document store from settings.

    Returns:
        A live SqlAlchemyDocumentStore bound to DATABASE_URL.

    Raises:
        ProblemException: 503 when DATABASE_URL is not configured.
    """
    global _document_store_cache
    with _singleton_lock:
        if _document_store_cache is None:
            from backend.app.adapters.document_store import SqlAlchemyDocumentStore
            settings = get_settings()
            if not settings.database_url:
                raise service_unavailable("The document store is not configured.")
            _document_store_cache = SqlAlchemyDocumentStore.from_database_url(settings.database_url)
    return _document_store_cache


_router_cache: Router | None = None


def _build_router_llm() -> RouterLLM | None:
    """Select the routing LLM implementation from ``LLM_PROVIDER``.

    ``LLM_PROVIDER=offline`` (or ``local``/``none``) returns the deterministic
    :class:`router.local_llm.HeuristicRouterLLM`, which needs no credentials and no
    network. Any other value (the default, ``anthropic``) returns ``None`` so
    ``router.route`` uses its singleton ``ClaudeHaikuRouterLLM``.

    Returns:
        A ``RouterLLM`` implementation, or ``None`` to use the hosted default.
    """
    if get_settings().is_offline_llm:
        from router.local_llm import HeuristicRouterLLM

        logger.info("Routing LLM provider: offline heuristic (no API key required)")
        return HeuristicRouterLLM()
    return None


def _router_singleton() -> Router:
    """Build the process-wide router adapter over the live ``router`` package.

    Calls ``_document_store_singleton`` while holding ``_singleton_lock``.
    Using ``threading.RLock`` prevents the deadlock that would occur with a
    plain ``Lock`` when the router and document-store singletons are first
    constructed concurrently (issue #222).

    Returns:
        A live RouterModuleAdapter joined to the document store.
    """
    global _router_cache
    with _singleton_lock:
        if _router_cache is None:
            from router import route as router_route

            from backend.app.adapters.router import RouterModuleAdapter

            llm = _build_router_llm()
            route_callable = (
                functools.partial(router_route, llm=llm) if llm is not None else router_route
            )
            # FR-013: fuse the router's TOC-digest ranking with lexical evidence
            # from the document's real chunk text (the retriever's warm BM25
            # index). Never invokes a generation model - routing-only contract
            # (ADV-006) is preserved.
            scorer = getattr(get_retriever(), "section_scores", None)
            _router_cache = RouterModuleAdapter(
                _document_store_singleton(), route_callable, section_scorer=scorer
            )
    return _router_cache


_ingestor_cache: Ingestor | None = None


def _ingestor_singleton() -> Ingestor:
    """Build the process-wide ingestor adapter over the live pipeline.

    Returns:
        A live PipelineIngestor composed with the production collaborators
        (multi-format parser, OpenAI/BGE embedder, db + Qdrant stores).

    Raises:
        ProblemException: 503 when neither DATABASE_SYNC_URL nor
            DATABASE_URL is configured.
    """
    global _ingestor_cache
    with _singleton_lock:
        if _ingestor_cache is None:
            from backend.app.adapters.ingestor import PipelineIngestor
            from backend.app.adapters.stores import QdrantVectorStore, SqlAlchemySectionStore
            from ingestion.docx_parser import MultiFormatParser
            from ingestion.pipeline import ingest_document
            settings = get_settings()
            sync_url = settings.database_sync_url
            if not sync_url and settings.database_url:
                from sqlalchemy.engine.url import make_url as _make_url
                _parsed = _make_url(settings.database_url)
                sync_url = str(_parsed.set(drivername="postgresql+psycopg"))
            if not sync_url:
                raise service_unavailable("The ingestion section store is not configured.")
            from ingestion.ocr import build_ocr_provider

            ocr_provider = build_ocr_provider(
                azure_endpoint=os.environ.get("AZURE_DOC_INTELLIGENCE_ENDPOINT"),
                azure_key=os.environ.get("AZURE_DOC_INTELLIGENCE_KEY"),
                prefer_tesseract=(os.environ.get("OCR_PROVIDER", "").lower() == "tesseract"),
            )
            section_store = SqlAlchemySectionStore.from_database_url(sync_url)
            from ingestion.qa_dataset import select_qa_generator

            def build_qa_generator() -> object | None:
                """Resolve the configured Q&A dataset generator (STORY-039)."""
                return select_qa_generator(
                    settings.qa_generator_provider,
                    settings.gemini_api_key,
                    settings.gemini_model,
                )

            _ingestor_cache = PipelineIngestor(
                # One parser for every uploadable format: PDF goes to PyMuPDF
                # (encrypted-PDF handling included), Word to the DOCX parser.
                parser=MultiFormatParser(),
                embedder=build_embedder(),
                section_store=section_store,
                vector_store=QdrantVectorStore(
                    url=settings.qdrant_url,
                    local_path=settings.qdrant_local_path,
                ),
                ingest=ingest_document,
                ocr_provider=ocr_provider,
                warmer=_warm_retrieval_index,
                qa_generator=build_qa_generator(),
                # The structure store doubles as the Q&A pair store: pairs are
                # per-document rows replaced on every successful ingest.
                qa_store=section_store,
                qa_pairs_per_section=max(1, settings.qa_pairs_per_section),
            )
    return _ingestor_cache


_generation_llm_cache: GenerationLLM | None = None


def build_embedder() -> Embedder:
    """Select the embedding adapter from ``EMBEDDING_PROVIDER``.

    ``EMBEDDING_PROVIDER=offline`` returns the deterministic
    :class:`ingestion.embedder.HashingEmbedder` so ingestion and retrieval work with
    no API key and no model download. The default is the ADR-6 chain:
    OpenAI ``text-embedding-3-small`` primary, BGE-M3 multilingual fallback.

    The same adapter is used for ingestion (document vectors) and for retrieval
    (query vectors), so both live in the same vector space.

    Returns:
        An object satisfying the ``ingestion.embedder.Embedder`` Protocol.
    """
    from ingestion.embedder import BgeM3Embedder, FallbackEmbedder, HashingEmbedder, OpenAIEmbedder

    if get_settings().is_offline_embeddings:
        logger.info("Embedding provider: offline hashing embedder (deterministic)")
        return HashingEmbedder()
    return FallbackEmbedder(OpenAIEmbedder(), BgeM3Embedder())


def _generation_llm_singleton() -> GenerationLLM:
    """Build the process-wide generation adapter for the configured provider.

    ``LLM_PROVIDER=offline`` returns the deterministic, fully grounded
    :class:`ExtractiveGenerationLLM` (no API key, no network). The default is the
    Claude streaming adapter.

    Returns:
        A live GenerationLLM implementation.
    """
    global _generation_llm_cache
    with _singleton_lock:
        if _generation_llm_cache is None:
            from backend.app.adapters.generation import ClaudeGenerationLLM
            from backend.app.settings import get_settings

            if get_settings().is_offline_llm:
                from backend.app.adapters.generation import ExtractiveGenerationLLM

                logger.info(
                    "Generation LLM provider: offline extractive (no API key required)"
                )
                _generation_llm_cache = ExtractiveGenerationLLM()
            else:
                settings = get_settings()
                _generation_llm_cache = ClaudeGenerationLLM(
                    thinking_budget_tokens=settings.generation_thinking_budget_tokens
                )
    return _generation_llm_cache


def get_document_store() -> DocumentStore:
    """Provide the live structure-store accessor.

    Returns:
        A :class:`DocumentStore` implementation backed by ``db.models``.
    """
    return _document_store_singleton()


def get_router() -> Router:
    """Provide the live in-process router.

    Returns:
        A :class:`Router` implementation backed by the ``router`` package.
    """
    return _router_singleton()


def get_ingestor() -> Ingestor:
    """Provide the live ingestion pipeline.

    Returns:
        An :class:`Ingestor` implementation backed by ``ingestion.ingest_document``.
    """
    return _ingestor_singleton()


_qa_pair_store_cache: object | None = None


def get_qa_pair_store() -> QaQueryStore:
    """Provide the process-wide Q&A pair store (STORY-039).

    The synchronous structure store owns the ``qa_pairs`` table; sharing its
    engine/session factory with ingestion keeps the two write paths consistent.

    Returns:
        A store exposing ``qa_pair_counts`` and ``list_qa_pairs``.

    Raises:
        ProblemException: 503 when no sync database URL is configured.
    """
    global _qa_pair_store_cache
    with _singleton_lock:
        if _qa_pair_store_cache is None:
            settings = get_settings()
            sync_url = settings.database_sync_url
            if not sync_url and settings.database_url:
                from sqlalchemy.engine.url import make_url as _make_url

                _parsed = _make_url(settings.database_url)
                sync_url = str(_parsed.set(drivername="postgresql+psycopg"))
            if not sync_url:
                raise service_unavailable("The Q&A pair store is not configured.")
            from backend.app.adapters.stores import SqlAlchemySectionStore

            _qa_pair_store_cache = SqlAlchemySectionStore.from_database_url(sync_url)
    return _qa_pair_store_cache  # type: ignore[return-value]


_quiz_session_store_cache: object | None = None


def get_quiz_session_store() -> QuizSessionStore:
    """Provide the process-wide quiz session store (STORY-042).

    Shares the sync engine with the Q&A pair store so both derived-content
    stores see the same database and the erasure purge covers both.

    Returns:
        A :class:`QuizSessionStore`.

    Raises:
        ProblemException: 503 when no sync database URL is configured.
    """
    global _quiz_session_store_cache
    with _singleton_lock:
        if _quiz_session_store_cache is None:
            settings = get_settings()
            sync_url = settings.database_sync_url
            if not sync_url and settings.database_url:
                from sqlalchemy.engine.url import make_url as _make_url

                _parsed = _make_url(settings.database_url)
                sync_url = str(_parsed.set(drivername="postgresql+psycopg"))
            if not sync_url:
                raise service_unavailable("The quiz session store is not configured.")
            from backend.app.adapters.stores import QuizSessionStore

            _quiz_session_store_cache = QuizSessionStore.from_database_url(sync_url)
    return _quiz_session_store_cache  # type: ignore[return-value]


def get_generation_llm() -> GenerationLLM:
    """Provide the live streaming generation LLM.

    Returns:
        A :class:`GenerationLLM` implementation backed by Anthropic Claude.
    """
    return _generation_llm_singleton()


_retriever_cache: Retriever | None = None


def _warm_retrieval_index(tenant_id: str, doc_id: str) -> bool:
    """Precompute a document's lexical index right after ingest (NFR-001).

    Args:
        tenant_id: Owning tenant.
        doc_id: The freshly ingested document.

    Returns:
        True when the index is now cached.
    """
    retriever = get_retriever()
    warm = getattr(retriever, "warm", None)
    if warm is None:
        return False
    try:
        return bool(warm(tenant_id, doc_id))
    except Exception:  # noqa: BLE001 - warm-up is best-effort only
        logger.warning("retrieval warm-up failed", exc_info=True)
        return False


def get_retriever() -> Retriever:
    """Provide the targeted-retrieval collaborator for the answer path (FR-006).

    Returns a Qdrant-backed retriever when ``QDRANT_URL`` is configured, and a
    :class:`NullRetriever` otherwise. The null collaborator keeps the answer path
    working (routing-scope-only answers) in environments without a vector store
    instead of failing the request, which is the documented graceful-degradation
    behaviour (NFR-013).

    Returns:
        A :class:`Retriever` implementation.
    """
    global _retriever_cache
    with _singleton_lock:
        if _retriever_cache is None:
            from backend.app.adapters.stores import NullRetriever

            settings = get_settings()
            if settings.qdrant_url or settings.qdrant_local_path:
                from retrieval.rerank import build_reranker

                from backend.app.adapters.retrieval import HybridRetriever

                _retriever_cache = HybridRetriever(
                    build_embedder(),
                    url=settings.qdrant_url,
                    local_path=settings.qdrant_local_path,
                    reranker=build_reranker(),
                    fusion=settings.retrieval_fusion,
                    enable_lexical=settings.hybrid_search,
                    enable_prf=settings.query_rewrite,
                )
            else:
                logger.warning(
                    "QDRANT_URL is not configured; targeted retrieval is disabled "
                    "and answers fall back to routing scope only (NFR-013)."
                )
                _retriever_cache = NullRetriever()
    return _retriever_cache


async def _dispose_engines() -> None:
    """Dispose all SQLAlchemy engine connection pools on application shutdown.

    Called by the application lifespan handler so that pooled database
    connections are cleanly closed before the process exits (issues #157,
    #203).  Engines that were never initialised (e.g. in tests that do not
    reach the database) are silently skipped.
    """
    global _document_store_cache

    with _singleton_lock:
        store = _document_store_cache

    if store is not None:
        try:
            engine = getattr(store, "_engine", None)
            if engine is not None:
                await engine.dispose()
        except Exception:
            logger.warning("Error disposing document store engine on shutdown", exc_info=True)
