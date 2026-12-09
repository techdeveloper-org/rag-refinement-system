"""Ingestor adapter binding ``ingestion.ingest_document`` to the backend Protocol.

The backend :class:`Ingestor` Protocol is ``ingest_document(tenant_id, content,
filename, title, domain, no_retention, residency_region, ocr) -> IngestOutcome``.
The ``ingestion`` package exposes ``ingest_document(doc: IngestInput, *, parser,
embedder, section_store, vector_store, llm_refiner=None) -> dict`` returning
``{doc_id, toc, section_rows_written, chunks_upserted, fallback_only}``.

This adapter (FIX-C-02) translates the backend kwargs into an ``IngestInput`` and
the injected collaborators, runs the synchronous pipeline in a worker thread (so
the async event loop is never blocked), and maps the result dict onto
:class:`IngestOutcome`. ``ingest_status`` is derived from the retention flag and
the pipeline's ``fallback_only``; ``deduplicated`` is detected by a pre-call hash
lookup on the section store; ``total_pages`` is read from the resolved TOC. The
pipeline's TOC dicts (``{level, title, page_start, page_end}``) are shaped into
:class:`SectionRecord` entries whose section ids are derived through
``ingestion.section_id_for`` - the single source of truth shared with the
pipeline (FIX-1) - so the adapter's TOC ids exactly match the prefixed, hyphen-free
ids the pipeline persisted to Postgres and stamped on Qdrant payloads, and so they
satisfy the backend ``SectionId`` schema pattern.
"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import AsyncIterator, Callable
from typing import Any

import anyio

from backend.app.api.interfaces import DependencyUnavailable, IngestOutcome, SectionRecord
from ingestion import section_id_for
from ingestion.embedder import EmbedderDimensionError
from ingestion.ocr import OcrUnavailableError
from ingestion.parser import ParseError, Parser
from ingestion.pipeline import (
    IngestInput,
    SectionStore,
    VectorStore,
)
from ingestion.toc_extractor import LlmRefiner

IngestCallable = Callable[..., dict[str, Any]]
"""Signature of ``ingestion.ingest_document`` (kept injectable for tests)."""

_logger = logging.getLogger(__name__)

_INGEST_STATUS_FALLBACK = "fallback_only"
_INGEST_STATUS_EPHEMERAL = "ephemeral"
_INGEST_STATUS_INDEXED = "indexed"


def _toc_to_records(
    doc_id: str, tenant_id: str, toc: list[dict[str, Any]]
) -> list[SectionRecord]:
    """Shape the pipeline's TOC dicts into backend SectionRecord entries.

    Section ids are derived through ``ingestion.section_id_for`` (FIX-1), the
    single source of truth shared with the pipeline, so the adapter's TOC ids are
    byte-for-byte identical to the prefixed, hyphen-free ids the pipeline persisted
    and so they satisfy the backend ``SectionId`` schema pattern.

    Args:
        doc_id: Owning document id (seed for the canonical section ids).
        tenant_id: Owning tenant (IDOR guard).
        toc: Pipeline TOC dicts ``{level, title, page_start, page_end}`` in order.

    Returns:
        One :class:`SectionRecord` per TOC entry, with canonical section ids.
    """
    records = []
    for ordinal, entry in enumerate(toc):
        level_raw = entry.get("level", 1)
        level = int(level_raw) if level_raw is not None else 1
        records.append(
            SectionRecord(
                section_id=section_id_for(doc_id, ordinal),
                tenant_id=tenant_id,
                title=entry.get("title"),
                level=level,
                page_start=int(entry.get("page_start") or 1),
                page_end=int(entry.get("page_end") or 1),
            )
        )
    return records



def _ingest_status(*, no_retention: bool, fallback_only: bool) -> str:
    """Map retention + structure flags onto the IngestResponse status enum.

    Args:
        no_retention: True when the no-retention (ephemeral) path was used.
        fallback_only: True when no structure was detected (Scenario C).

    Returns:
        One of ``ephemeral`` | ``fallback_only`` | ``indexed``.
    """
    if no_retention:
        return _INGEST_STATUS_EPHEMERAL
    if fallback_only:
        return _INGEST_STATUS_FALLBACK
    return _INGEST_STATUS_INDEXED


class PipelineIngestor:
    """Adapts ``ingestion.ingest_document`` to the backend Ingestor Protocol.

    Composes the synchronous parse -> TOC -> chunk -> embed -> upsert pipeline with
    the injected collaborators (parser, embedder, section store, vector store) and
    runs it off the event loop, then maps the result onto :class:`IngestOutcome`.
    The ``residency_region`` and ``ocr`` backend kwargs are accepted for contract
    parity; the pipeline derives structure from content, so ``ocr`` does not change
    the call shape and ``residency_region`` is document metadata recorded upstream.
    """

    def __init__(
        self,
        *,
        parser: Parser,
        embedder: Any,
        section_store: SectionStore,
        vector_store: VectorStore,
        ingest: IngestCallable,
        llm_refiner: LlmRefiner | None = None,
        ocr_provider: object | None = None,
        warmer: Callable[[str, str], object] | None = None,
        qa_generator: object | None = None,
        qa_store: object | None = None,
        qa_pairs_per_section: int = 3,
    ) -> None:
        """Bind the adapter to the pipeline and its collaborators.

        Args:
            parser: Injected PDF parser (Protocol).
            embedder: Injected embedding adapter (1536-dim).
            section_store: Injected Postgres-facing section store (Protocol).
            vector_store: Injected Qdrant-facing vector store (Protocol).
            ingest: The ``ingestion.ingest_document`` callable.
            llm_refiner: Optional Scenario-B header refiner hook.
            ocr_provider: Optional OCR provider used for scanned PDFs (FR-017).
            warmer: Optional callable ``(tenant_id, doc_id) -> bool`` run after a
                successful ingest to precompute the retrieval index, so the first
                query does not pay the cold-start build (NFR-001).
            qa_generator: Optional STORY-039 Q&A dataset generator wired through
                to the pipeline (Gemini or the deterministic offline one).
            qa_store: Optional durable pair store for the generated dataset.
            qa_pairs_per_section: Maximum pairs generated per section.
        """
        self._parser = parser
        self._embedder = embedder
        self._section_store = section_store
        self._vector_store = vector_store
        self._ingest = ingest
        self._ocr_provider = ocr_provider
        self._warmer = warmer
        self._force_ocr = False
        self._llm_refiner = llm_refiner
        self._qa_generator = qa_generator
        self._qa_store = qa_store
        self._qa_pairs_per_section = qa_pairs_per_section
        # Single-writer gate for the ingestion pipeline (prodtest finding F1).
        # Concurrent pipeline runs each open store sessions; on the SQLite dev
        # store the driver raised ``sqlite3.InterfaceError: bad parameter or
        # other API misuse`` under parallel writes, surfacing as generic 500s.
        # Ingestion is a rare, heavy operation, so serializing it is safe and
        # keeps the store contract (one writer at a time) without changing the
        # store adapters. Reads (route/answer) are unaffected.
        self._pipeline_lock = threading.Lock()

    def _run_pipeline(
        self, doc: IngestInput, progress: Callable[[str, dict[str, Any]], None] | None = None
    ) -> tuple[dict[str, Any], bool]:
        """Run the synchronous pipeline and detect prior-existence for dedup.

        The ``pre_existing`` flag is read from the pipeline result dict rather than
        from a pre-ingest hash lookup, eliminating the TOCTOU race where two
        concurrent identical uploads both see ``existing=None`` before either ingest
        completes (F-06).

        Args:
            doc: The composed ingest input.
            progress: Optional observer receiving ``(step, detail)`` events from
                the pipeline stages (parse/toc/sections/embedding/indexing/
                qa_dataset/done).

        Returns:
            A tuple of (pipeline result dict, deduplicated flag). The dedup flag is
            True when the pipeline reports the content hash was already present.
        """
        with self._pipeline_lock:
            result = self._ingest(
                doc,
                parser=self._parser,
                embedder=self._embedder,
                section_store=self._section_store,
                vector_store=self._vector_store,
                llm_refiner=self._llm_refiner,
                ocr_provider=self._ocr_provider,
                force_ocr=self._force_ocr,
                qa_generator=self._qa_generator,
                qa_store=self._qa_store,
                qa_pairs_per_section=self._qa_pairs_per_section,
                progress=progress,
                pdf_password=getattr(self, "_pdf_password", None),
            )
        deduplicated = bool(result.get("pre_existing", False))
        return result, deduplicated

    def _raise_pipeline_problem(self, exc: Exception) -> None:
        """Re-raise pipeline failures as their API problem types.

        Shared by the buffered ingest and the streaming ingest so both surface
        identical error codes. Unmapped exceptions are returned untouched (the
        caller re-raises them).

        Args:
            exc: The exception raised by the pipeline thread.
        """
        from backend.app.errors import ProblemException

        if isinstance(exc, ProblemException | DependencyUnavailable):
            raise exc
        if isinstance(exc, EmbedderDimensionError):
            raise ProblemException(
                status_code=500,
                code="EMBEDDER_MISCONFIGURATION",
                title="Embedder misconfiguration",
                detail=str(exc),
            ) from exc
        if isinstance(exc, OcrUnavailableError):
            raise ProblemException(
                status_code=422,
                code="OCR_UNAVAILABLE",
                title="Unprocessable Content",
                detail=str(exc),
            ) from exc
        if isinstance(exc, ParseError):
            raise ProblemException(
                status_code=422,
                code="PARSE_ERROR",
                title="Unprocessable Content",
                detail=str(exc),
            ) from exc
        if isinstance(exc, OSError):
            _logger.error("Dependency unavailable during ingest: %s", exc, exc_info=True)
            raise DependencyUnavailable("Ingestion pipeline dependency failed") from exc

    async def ingest_document_stream(
        self,
        tenant_id: str,
        content: bytes,
        filename: str,
        title: str | None,
        domain: str | None,
        no_retention: bool,
        residency_region: str,
        ocr: bool,
        force_reingest: bool = False,
        pdf_password: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run the ingest, streaming each pipeline stage as it completes.

        Yields ``{"event": "progress", "step": ..., ...counts}`` dicts as the
        pipeline advances (parse -> toc -> sections -> embedding -> indexing ->
        qa_dataset), then exactly one terminal event: ``{"event": "final",
        "outcome": <IngestOutcome-shaped dict>}`` on success or
        ``{"event": "error", "code": ..., "detail": ...}`` on failure. The
        HTTP status is already 200 when the stream starts, so errors must travel
        in-band - the client renders them from the error event.

        Yields:
            Progress, final and error event dicts in order.
        """
        from backend.app.errors import ProblemException

        self._force_ocr = bool(ocr)
        self._pdf_password = pdf_password
        doc = IngestInput(
            data=content,
            tenant_id=tenant_id,
            title=title,
            domain=domain,
            no_retention=no_retention,
            residency_region=residency_region,
            force_reingest=force_reingest,
            filename=filename,
        )
        # The observer fires from the worker thread, so the bridge must be a
        # thread-safe queue - anyio memory streams are not thread-safe.
        bridge: queue.Queue[dict[str, Any] | None] = queue.Queue()

        def observe(step: str, detail: dict[str, Any]) -> None:
            bridge.put({"event": "progress", "step": step, **detail})

        async def emit_error(code: str, title: str, detail: str) -> None:
            bridge.put({"event": "error", "code": code, "title": title, "detail": detail})

        async def runner() -> None:
            try:
                try:
                    result, deduplicated = await anyio.to_thread.run_sync(
                        self._run_pipeline, doc, observe
                    )
                except Exception as exc:
                    # Map to the API problem types; anything unmapped (ValueError,
                    # TypeError, AssertionError) must STILL become an in-band error
                    # event - re-raising here would tear the already-started SSE
                    # stream down without telling the client why.
                    mapped: ProblemException | DependencyUnavailable | None = None
                    try:
                        self._raise_pipeline_problem(exc)
                    except (ProblemException, DependencyUnavailable) as caught:
                        mapped = caught
                    if isinstance(mapped, ProblemException):
                        await emit_error(
                            mapped.code, mapped.title, mapped.detail or mapped.title
                        )
                        return
                    if isinstance(mapped, DependencyUnavailable):
                        await emit_error(
                            "DEPENDENCY_UNAVAILABLE",
                            "Dependency unavailable",
                            str(mapped) or "The ingestion pipeline failed.",
                        )
                        return
                    await emit_error(
                        "INGEST_FAILED",
                        "Ingestion failed",
                        f"{type(exc).__name__}: {exc}",
                    )
                    return
                doc_id_str = str(result["doc_id"])
                try:
                    from router.graph import invalidate_toc_cache

                    invalidate_toc_cache(doc_id_str)
                except ImportError:
                    pass
                except Exception as exc:  # noqa: BLE001 - cache clear is best-effort
                    _logger.warning(
                        "Failed to invalidate router TOC cache after ingest: %s",
                        exc,
                        exc_info=True,
                    )
                fallback_only = bool(result.get("fallback_only", False))
                if (
                    self._warmer is not None
                    and not deduplicated
                    and not no_retention
                    and not fallback_only
                ):
                    try:
                        await anyio.to_thread.run_sync(self._warmer, tenant_id, doc_id_str)
                    except Exception:  # noqa: BLE001 - warm-up is an optimization only
                        _logger.warning(
                            "retrieval warm-up failed; first query will build the index",
                            exc_info=True,
                            extra={"doc_id": doc_id_str},
                        )
                bridge.put(
                    {
                        "event": "final",
                        "outcome": {
                            "doc_id": doc_id_str,
                            "title": result.get("title") or title,
                            "total_pages": int(result.get("total_pages") or 0),
                            # The streamed outcome must carry the same TOC the
                            # non-streaming response does: a client renders its
                            # success state (and deep-links) from these sections,
                            # and an indexed document with a real TOC used to
                            # arrive here without one.
                            "toc": [
                                {
                                    "section_id": record.section_id,
                                    "level": record.level,
                                    "title": record.title or "",
                                    "page_start": record.page_start,
                                    "page_end": record.page_end,
                                    "summary": record.summary,
                                }
                                for record in _toc_to_records(
                                    doc_id_str,
                                    tenant_id,
                                    list(result.get("toc") or []),
                                )
                            ],
                            "ingest_status": _ingest_status(
                                no_retention=no_retention, fallback_only=fallback_only
                            ),
                            "deduplicated": deduplicated,
                            "qa_pairs_generated": int(
                                result.get("qa_pairs_generated") or 0
                            ),
                        },
                    }
                )
            finally:
                # Unblocks the consumer even when the runner dies unexpectedly.
                bridge.put(None)

        async with anyio.create_task_group() as task_group:
            task_group.start_soon(runner)
            while True:
                try:
                    event = bridge.get_nowait()
                except queue.Empty:
                    await anyio.sleep(0.02)
                    continue
                if event is None:
                    break
                yield event

    async def ingest_document(
        self,
        tenant_id: str,
        content: bytes,
        filename: str,
        title: str | None,
        domain: str | None,
        no_retention: bool,
        residency_region: str,
        ocr: bool,
        force_reingest: bool = False,
        pdf_password: str | None = None,
    ) -> IngestOutcome:
        """Run the real ingestion pipeline and map its result to IngestOutcome.

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            content: Raw uploaded PDF bytes.
            filename: Original filename (recorded; not part of the pipeline input).
            title: Optional document title.
            domain: Optional domain label.
            no_retention: When True, persist nothing (DPDP no-retention mode).
            residency_region: Data-residency region (document metadata, FR-028).
            ocr: OCR-fallback flag (contract parity; structure is content-derived).
            pdf_password: Optional password for encrypted PDFs; forwarded to the
                parser only, never persisted or logged.

        Returns:
            An :class:`IngestOutcome` mirroring the openapi IngestResponse.
        """
        # Pass residency_region into IngestInput so the pipeline persists it
        # atomically inside the Postgres transaction that runs before Qdrant
        # upsert, eliminating the DPDP split-brain window (issue #205).
        self._force_ocr = bool(ocr)
        self._pdf_password = pdf_password
        doc = IngestInput(
            data=content,
            tenant_id=tenant_id,
            title=title,
            domain=domain,
            no_retention=no_retention,
            residency_region=residency_region,
            force_reingest=force_reingest,
            filename=filename,
        )
        try:
            result, deduplicated = await anyio.to_thread.run_sync(self._run_pipeline, doc)
        except Exception as exc:
            self._raise_pipeline_problem(exc)
            raise

        doc_id_str = str(result["doc_id"])
        try:
            from router.graph import invalidate_toc_cache
            invalidate_toc_cache(doc_id_str)
        except ImportError:
            pass
        except Exception as exc:
            _logger.warning(
                "Failed to invalidate router TOC cache after ingest: %s",
                exc,
                exc_info=True,
            )

        toc = list(result.get("toc") or [])
        fallback_only = bool(result.get("fallback_only", False))
        extracted_title = result.get("title") or title

        # Warm the hybrid-retrieval index for this document (NFR-001). Best-effort:
        # a warm-up failure must never fail the ingest - the first query simply
        # pays the index build instead.
        if (
            self._warmer is not None
            and not deduplicated
            and not no_retention
            and not fallback_only
        ):
            try:
                await anyio.to_thread.run_sync(self._warmer, tenant_id, doc_id_str)
            except Exception:  # noqa: BLE001 - warm-up is an optimization only
                _logger.warning(
                    "retrieval warm-up failed; first query will build the index",
                    exc_info=True,
                    extra={"doc_id": doc_id_str},
                )

        return IngestOutcome(
            doc_id=doc_id_str,
            title=extracted_title,
            total_pages=int(result.get("total_pages") or 0),
            toc=_toc_to_records(doc_id_str, tenant_id, toc),
            ingest_status=_ingest_status(
                no_retention=no_retention, fallback_only=fallback_only
            ),
            deduplicated=deduplicated,
            qa_pairs_generated=int(result.get("qa_pairs_generated") or 0),
        )
