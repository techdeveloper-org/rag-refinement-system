"""Personal-tool streaming endpoint: POST /v1/answer (answerQuery).

Routes the query, performs the routed retrieval, then streams the generated
answer token-by-token over Server-Sent Events (HLD 7.3). The stream emits
repeated ``event: token`` messages (TokenEvent), a terminal ``event: final``
message (AnswerFinalEvent with ``{answer, citations[], routing{}}``), and -
when a failure occurs after the 200 has been sent - an ``event: error``
message carrying an RFC-7807 Problem (AC-ADV-002).

Non-streaming errors (auth, validation, not-found) are returned as a normal
problem+json response **before** the stream opens.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from backend.app.api.dependencies import (
    get_document_store,
    get_generation_llm,
    get_retriever,
    get_router,
)
from backend.app.api.helpers import new_query_id
from backend.app.api.interfaces import (
    DependencyUnavailable,
    DocumentStore,
    GenerationLLM,
    RetrievedPassage,
    Retriever,
    RoutedSection,
    Router,
    RouterDecision,
)
from backend.app.api.schemas import (
    AnswerFinalEvent,
    AnswerRequest,
    Citation,
    Passage,
    RoutingSummary,
    TokenEvent,
)
from backend.app.errors import (
    document_not_found,
    internal_error,
    service_unavailable,
)
from backend.app.security.auth import Principal
from backend.app.security.rate_limit import rate_limit
from ingestion.ids import whole_document_section_id

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["Answers"])

_SSE_MEDIA_TYPE = "text/event-stream"

_RETRIEVAL_TOP_K = 6
"""Fallback chunk budget when settings cannot be read (FR-006)."""

_MAX_CONTEXT_CHARS_PER_SECTION = 2000
"""Cap on retrieved evidence text attached per section (token-budget guard)."""


def retrieve_scoped_context(
    retriever: Retriever,
    principal_tenant: str,
    query: str,
    decision: RouterDecision,
    document_id: str,
    *,
    rerank: bool = False,
) -> tuple[list[RoutedSection], dict[str, object] | None]:
    """Attach retrieved passage text to each routed section (FR-006/FR-013).

    Runs hybrid retrieval inside ``tenant_id`` + the routed section scope
    and joins the returned passages back onto the sections that admitted them, so
    the answer is generated from real document text instead of section titles.

    Degradation: any retrieval failure (vector store down, missing embedder, no
    matching chunk) leaves the section list unchanged, so the answer falls back to
    routing-scope-only behaviour rather than failing the request (NFR-013).

    When the router itself fell back (no section cleared the threshold), the PRD
    promises that "the caller falls back to full-document retrieval automatically"
    - and this endpoint IS that caller, so the whole document (still tenant- and
    doc-scoped, the OAQ-5 IDOR rule) is retrieved and grounded instead of
    returning a non-committal shrug.

    Args:
        retriever: The targeted-retrieval collaborator.
        principal_tenant: Caller tenant (IDOR guard, never optional).
        query: The user's question, embedded to search the chunk space.
        decision: The router decision defining the section scope.
        document_id: The requested document (used only when the router fell back).

    Returns:
        The routed sections, each optionally carrying retrieved ``context``.
    """
    scope = decision.scope_sections or list(decision.relevant_sections)
    if not scope:
        return _retrieve_whole_document(
            retriever, principal_tenant, query, decision, document_id, rerank=rerank
        )
    section_ids = [section.section_id for section in scope]
    section_titles = {section.section_id: section.title for section in scope}
    diagnostics: dict[str, object] | None = None
    try:
        if hasattr(retriever, "retrieve_with_diagnostics"):
            passages, diag = retriever.retrieve_with_diagnostics(
                tenant_id=principal_tenant,
                query=query,
                section_ids=section_ids,
                doc_ids=[document_id],
                top_k=_RETRIEVAL_TOP_K,
                rerank=rerank,
                section_titles=section_titles,
            )
            diagnostics = diag.as_dict()
        else:
            passages = retriever.retrieve(
                tenant_id=principal_tenant,
                query=query,
                section_ids=section_ids,
                doc_ids=[document_id],
                top_k=_RETRIEVAL_TOP_K,
                rerank=rerank,
                section_titles=section_titles,
            )
    except Exception:  # noqa: BLE001 - retrieval degradation must never 500 the answer
        _logger.warning(
            "targeted retrieval failed; answering from routing scope only",
            exc_info=True,
            extra={"document_id": document_id, "sections": section_ids},
        )
        return list(decision.relevant_sections), diagnostics

    by_section: dict[str, list[RetrievedPassage]] = {}
    for passage in passages:
        by_section.setdefault(passage.section_id, []).append(passage)

    enriched: list[RoutedSection] = []
    for section in scope:
        candidates = sorted(
            by_section.get(section.section_id, []), key=lambda item: -item.score
        )
        context = "\n\n".join(
            passage.text.strip() for passage in candidates
        )[:_MAX_CONTEXT_CHARS_PER_SECTION]
        enriched.append(
            RoutedSection(
                section_id=section.section_id,
                title=section.title,
                page_start=section.page_start,
                page_end=section.page_end,
                confidence=section.confidence,
                document_id=section.document_id,
                context=context,
            )
        )
    return enriched, diagnostics


_FALLBACK_SECTION_TITLE = "Whole document (router fallback)"
"""Synthetic section title shown in citations when routing fell back."""


def _retrieve_whole_document(
    retriever: Retriever,
    principal_tenant: str,
    query: str,
    decision: RouterDecision,
    document_id: str,
    *,
    rerank: bool = False,
) -> tuple[list[RoutedSection], dict[str, object] | None]:
    """Ground the answer on the whole document after a routing fallback (PRD).

    The router reported ``fallback=True``: no section cleared the confidence
    threshold. Rather than answering "no section met the threshold", retrieve the
    best passages across the requested document (never the tenant corpus - the
    OAQ-5 IDOR rule) and attach them to one synthetic whole-document section so
    generation and citations keep working unchanged.

    Args:
        retriever: The targeted-retrieval collaborator.
        principal_tenant: Caller tenant (IDOR guard).
        query: The user's question.
        decision: The fallback router decision.
        document_id: The document to retrieve from.
        rerank: Apply the configured reranker.

    Returns:
        A one-element section list carrying the whole-document context (or the
        unchanged empty scope when nothing could be retrieved).
    """
    diagnostics: dict[str, object] | None = None
    try:
        if hasattr(retriever, "retrieve_with_diagnostics"):
            passages, diag = retriever.retrieve_with_diagnostics(
                tenant_id=principal_tenant,
                query=query,
                section_ids=[],
                doc_ids=[document_id],
                top_k=_RETRIEVAL_TOP_K,
                rerank=rerank,
            )
            diagnostics = diag.as_dict()
        else:
            passages = retriever.retrieve(
                tenant_id=principal_tenant,
                query=query,
                section_ids=[],
                doc_ids=[document_id],
                top_k=_RETRIEVAL_TOP_K,
                rerank=rerank,
            )
    except Exception:  # noqa: BLE001 - retrieval degradation must never 500 the answer
        _logger.warning(
            "whole-document fallback retrieval failed; answering from routing scope only",
            exc_info=True,
            extra={"document_id": document_id},
        )
        return list(decision.relevant_sections), None
    if not passages:
        return list(decision.relevant_sections), diagnostics
    context = "\n\n".join(passage.text.strip() for passage in passages)[
        :_MAX_CONTEXT_CHARS_PER_SECTION
    ]
    pages = [passage.page for passage in passages if passage.page]
    # Synthetic id must satisfy the wire schema's ``^sec_[A-Za-z0-9]{6,}$``
    # pattern (Citation/TokenEvent validation), so derive a stable pseudo-section
    # id from the document id instead of embedding the raw doc id.
    synthetic_id = whole_document_section_id(document_id)
    synthetic = RoutedSection(
        section_id=synthetic_id,
        title=_FALLBACK_SECTION_TITLE,
        page_start=min(pages) if pages else 1,
        page_end=max(pages) if pages else 1,
        confidence=0.0,
        document_id=document_id,
        context=context,
    )
    return [synthetic], diagnostics


def _rerank_default() -> bool:
    """Return the configured default reranking behaviour (RERANK_DEFAULT).

    Returns:
        True when reranking should be applied even if the request omits it.
    """
    try:
        from backend.app.settings import get_settings

        return get_settings().rerank_default
    except Exception:  # noqa: BLE001 - settings must never break the answer path
        return False


def _sse_event(event: str, data: dict[str, object]) -> str:
    """Format a single Server-Sent Event frame.

    Args:
        event: The SSE event name (``token``, ``final``, or ``error``).
        data: The JSON-serializable data payload.

    Returns:
        A wire-format SSE frame terminated by a blank line.
    """
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


def _build_routing_summary(decision: RouterDecision) -> RoutingSummary:
    """Project a router decision into the SSE routing summary.

    Args:
        decision: The in-process router decision.

    Returns:
        A :class:`RoutingSummary` with index-aligned sections and confidences.
    """
    return RoutingSummary(
        sections=[section.section_id for section in decision.relevant_sections],
        confidence=[section.confidence for section in decision.relevant_sections],
        fallback=decision.fallback,
        rationale=decision.rationale,
    )


def _build_citations(decision: RouterDecision) -> list[Citation]:
    """Build the answer citations from the routed sections.

    Args:
        decision: The in-process router decision.

    Returns:
        A list of :class:`Citation` for each routed section.
    """
    return [
        Citation(
            section_id=section.section_id,
            section_title=section.title,
            page_start=section.page_start,
            page_end=section.page_end,
        )
        for section in decision.relevant_sections
    ]


def _build_passages(decision: RouterDecision) -> list[Passage] | None:
    """Project the retrieved section context into the final-event passages (FR-006).

    Args:
        decision: The grounded router decision.

    Returns:
        The evidence passages, or None when no section carried retrieved text so
        the field stays absent (backwards-compatible final-event shape).
    """
    passages: list[Passage] = []
    for section in decision.relevant_sections:
        context = (section.context or "").strip()
        if not context:
            continue
        passages.append(
            Passage(
                chunk_id=f"{section.section_id}:context",
                section_id=section.section_id,
                section_title=section.title,
                page=section.page_start,
                text=context,
            )
        )
    return passages or None


async def _answer_stream(
    query_id: str,
    query: str,
    decision: RouterDecision,
    generator: GenerationLLM,
    retrieval_diagnostics: dict[str, object] | None = None,
) -> AsyncIterator[str]:
    """Yield the SSE frames for one answer: tokens, then final (or error).

    A failure that occurs after streaming has begun is delivered as an
    ``event: error`` frame carrying a Problem (AC-ADV-002) - the 200 status
    has already been sent, so the error cannot change the HTTP status.

    Args:
        query_id: The correlation id for this answer.
        query: The user's question.
        decision: The router decision driving retrieval scope.
        generator: The streaming generation LLM.

    Yields:
        Wire-format SSE frames.
    """
    answer_buf = io.StringIO()
    try:
        async for token in generator.stream_answer(query, decision.relevant_sections):
            answer_buf.write(token)
            token_event = TokenEvent(query_id=query_id, token=token)
            yield _sse_event("token", token_event.model_dump(exclude_none=True))

        final = AnswerFinalEvent(
            query_id=query_id,
            answer=answer_buf.getvalue(),
            citations=_build_citations(decision),
            routing=_build_routing_summary(decision),
            passages=_build_passages(decision),
            retrieval=retrieval_diagnostics,
        )
        yield _sse_event("final", final.model_dump(exclude_none=True))
    except DependencyUnavailable as exc:
        problem = service_unavailable(
            str(exc) if exc.args else "An unexpected error occurred",
            query_id=query_id,
        )
        yield _sse_event("error", problem.to_problem())
    except asyncio.CancelledError:
        _logger.info("answer stream cancelled (client disconnect); query_id=%s", query_id)
        yield _sse_event(
            "error",
            {"type": "error", "code": "STREAM_CANCELLED", "detail": "Stream cancelled"},
        )
        raise
    except Exception:  # noqa: BLE001 - mid-stream failures become an SSE error event
        _logger.exception("unhandled error in answer stream; query_id=%s", query_id)
        problem = internal_error(query_id=query_id)
        yield _sse_event("error", problem.to_problem())


@router.post(
    "/answer",
    operation_id="answerQuery",
    responses={200: {"content": {_SSE_MEDIA_TYPE: {}}}},
)
async def answer_query(
    body: AnswerRequest,
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
    routing: Router = Depends(get_router),
    generator: GenerationLLM = Depends(get_generation_llm),
    retriever: Retriever = Depends(get_retriever),
) -> StreamingResponse:
    """Stream a generated, cited answer over Server-Sent Events.

    Auth, validation, ownership, and routing failures are returned as a normal
    RFC-7807 response **before** the stream opens. Once the 200 SSE stream is
    open, a mid-stream failure is delivered as an ``event: error`` frame.

    Args:
        body: The validated answer request (single document, ADV-006).
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store (IDOR guard).
        routing: The in-process router.
        generator: The streaming generation LLM.
        retriever: Targeted-retrieval collaborator used to ground the answer
            inside the routed section scope (FR-006).

    Returns:
        A :class:`StreamingResponse` of ``text/event-stream`` frames.

    Raises:
        ProblemException: 404 when the document is not owned by the caller;
            503 when routing is unreachable (pre-stream).
    """
    # Fix #166: log no_retention so downstream consumers can observe it.
    # TODO: forward no_retention to routing.route() and generator.stream_answer()
    # once those interfaces are updated to accept it (DPDP FR-027 enforcement).
    if body.no_retention:
        _logger.info(
            "no_retention=True on /v1/answer; query result must not be persisted",
            extra={"tenant_id": principal.tenant_id, "document_id": body.document_id},
        )

    try:
        document = await store.get_document(principal.tenant_id, body.document_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(
            exc.args[0] if exc.args and exc.args[0] else "Document store unavailable."
        ) from exc
    if document is None:
        raise document_not_found()

    if document.fallback_only:
        # Option B (whole-document RAG): a document with no detectable structure
        # has no TOC to route over, so routing is skipped and the answer is
        # grounded on the best passages across the requested document (still
        # tenant- and doc-scoped, the OAQ-5 IDOR rule). This replaces the old 422
        # "does not support section-level routing" rejection, which left scanned
        # and unstructured documents unusable for Q&A.
        grounded_sections, retrieval_diagnostics = await asyncio.to_thread(
            _retrieve_whole_document,
            retriever,
            principal.tenant_id,
            body.query,
            RouterDecision(
                relevant_sections=[],
                fallback=True,
                routing_time_ms=0,
                rationale="Document indexed without structure; answering from the whole document.",
            ),
            body.document_id,
            rerank=body.rerank or _rerank_default(),
        )
        query_id = new_query_id()
        response_headers = {
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
        if body.no_retention:
            response_headers["X-No-Retention"] = "true"
        return StreamingResponse(
            _answer_stream(
                query_id,
                body.query,
                RouterDecision(
                    relevant_sections=grounded_sections,
                    fallback=True,
                    routing_time_ms=0,
                    rationale=(
                        "Document indexed without structure; "
                        "answering from the whole document."
                    ),
                ),
                generator,
                retrieval_diagnostics,
            ),
            media_type=_SSE_MEDIA_TYPE,
            headers=response_headers,
        )

    try:
        decision = await routing.route(
            tenant_id=principal.tenant_id,
            document_ids=[body.document_id],
            query=body.query,
            confidence_threshold=body.confidence_threshold,
            max_sections=body.max_sections,
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Routing dependency unavailable.") from exc

    query_id = new_query_id()

    # FR-006: perform targeted retrieval inside the router-approved section scope
    # so the answer is grounded on real passage text. Degrades to routing scope
    # only when retrieval is unavailable (NFR-013).
    grounded_sections, retrieval_diagnostics = await asyncio.to_thread(
        retrieve_scoped_context,
        retriever,
        principal.tenant_id,
        body.query,
        decision,
        body.document_id,
        rerank=body.rerank or _rerank_default(),
    )
    grounded_decision = RouterDecision(
        relevant_sections=grounded_sections,
        fallback=decision.fallback,
        routing_time_ms=decision.routing_time_ms,
        rationale=decision.rationale,
    )

    response_headers = {
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    if body.no_retention:
        response_headers["X-No-Retention"] = "true"
    return StreamingResponse(
        _answer_stream(
            query_id, body.query, grounded_decision, generator, retrieval_diagnostics
        ),
        media_type=_SSE_MEDIA_TYPE,
        headers=response_headers,
    )
