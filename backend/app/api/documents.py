"""Document management + DPDP compliance endpoints.

Implements ingestDocument, listDocuments, getDocument, getDocumentToc,
deleteDocument (DPDP erasure, STORY-034 sibling), and exportDocumentData
(DPDP access, STORY-034). Every read/write is tenant-scoped through the
document store so a caller can never reach another tenant's document (IDOR
guard; a cross-tenant id resolves to None -> 404). deleteDocument returns 202
on success and a retryable 503 when the structure store is down (ADV-002).
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import functools
import json
import math
import os
import re
import secrets
from collections.abc import AsyncIterator
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, File, Form, Path, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse

from backend.app.adapters.stores import QuizSessionStore
from backend.app.api.dependencies import (
    get_document_store,
    get_ingestor,
    get_qa_pair_store,
    get_quiz_session_store,
)
from backend.app.api.helpers import build_pii_inventory
from backend.app.api.interfaces import (
    DependencyUnavailable,
    DocumentRecord,
    DocumentStore,
    Ingestor,
    SectionRecord,
)
from backend.app.api.schemas import (
    DataAccessExport,
    Document,
    DocumentListResponse,
    ErasureReceipt,
    IngestResponse,
    Pagination,
    QaDatasetResponse,
    QaPairEntry,
    QuizAttempt,
    QuizCitation,
    QuizHistoryResponse,
    QuizQuestion,
    QuizResultItem,
    QuizResultResponse,
    QuizStartResponse,
    QuizSubmitRequest,
    TocEntry,
    TocResponse,
)
from backend.app.errors import (
    ProblemException,
    document_not_found,
    payload_too_large,
    service_unavailable,
    unsupported_media_type,
    validation_error,
)
from backend.app.security.auth import Principal
from backend.app.security.rate_limit import rate_limit
from backend.app.settings import get_settings
from ingestion.docx_parser import (
    DOCX_FORMAT,
    LEGACY_DOC_FORMAT,
    LEGACY_DOC_NEEDS_CONVERTER_DETAIL,
    PDF_FORMAT,
    UNSUPPORTED_UPLOAD_DETAIL,
    legacy_doc_converter_available,
    sniff_format,
)
from ingestion.qa_dataset import QaQueryStore

router = APIRouter(prefix="/v1/documents", tags=["Documents"])

_SUPPORTED_UPLOAD_TYPE_MARKERS = ("pdf", "word", "officedocument.wordprocessingml", "msword")
_RESIDENCY_REGIONS = {"IN", "EU", "US", "GLOBAL"}
_UPLOAD_CHUNK_BYTES = 1 * 1024 * 1024
_DOC_ID_PATTERN = r"^doc_[A-Za-z0-9]{6,}$"

_DocumentIdPath = Annotated[str, Path(pattern=_DOC_ID_PATTERN)]


def _declared_type_is_uploadable(content_type: str | None) -> bool:
    """Return whether a request content type names an accepted upload media type.

    The browser sends one of three types for the files this endpoint takes:
    ``application/pdf``, the DOCX media type, or ``application/msword`` for a
    legacy .doc. Some clients send ``application/octet-stream`` for any binary
    file, and the bytes are what actually decide the format (see
    ``ingestion.docx_parser.sniff_format``), so that generic type is allowed here
    and the magic-byte gate below makes the real decision.

    Header parameters (``; charset=binary``) are stripped and the bare media type
    is lowercased before matching.

    Args:
        content_type: The raw request ``Content-Type`` header value, if any.

    Returns:
        True when the declared media type could be an ingestible document.
    """
    if not content_type:
        return True  # absent header: let the byte gate decide
    bare_type = content_type.split(";", 1)[0].strip().lower()
    if bare_type == "application/octet-stream":
        return True
    return any(marker in bare_type for marker in _SUPPORTED_UPLOAD_TYPE_MARKERS)


def _reject_unsupported_upload(content: bytes) -> None:
    """Raise the 415 problem for payload bytes that are not ingestible.

    Args:
        content: The raw upload bytes (already read and size-checked).

    Raises:
        ProblemException: 415 when the bytes are not a PDF/DOCX, or a legacy .doc
            on a server without the LibreOffice converter installed.
    """
    detected = sniff_format(content)
    if detected in (PDF_FORMAT, DOCX_FORMAT):
        return
    if detected == LEGACY_DOC_FORMAT:
        if not legacy_doc_converter_available():
            raise unsupported_media_type(LEGACY_DOC_NEEDS_CONVERTER_DETAIL)
        return
    raise unsupported_media_type(UNSUPPORTED_UPLOAD_DETAIL)


def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string.

    Returns:
        The timezone-aware current UTC timestamp.
    """
    return _dt.datetime.now(_dt.UTC).isoformat()


async def _read_capped(file: UploadFile, max_bytes: int) -> bytes:
    """Read the upload body in chunks, rejecting once the cap is exceeded.

    Streams the body in fixed-size chunks rather than reading an unbounded body
    into memory, so a hostile or accidental oversize upload is rejected with 413
    after at most ``max_bytes`` (plus one chunk) have been buffered.

    Args:
        file: The incoming multipart upload.
        max_bytes: Maximum number of body bytes to accept.

    Returns:
        The fully read body bytes when within the cap.

    Raises:
        ProblemException: 413 when the body exceeds ``max_bytes``.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise payload_too_large()
        chunks.append(chunk)
    return b"".join(chunks)


def _to_document_schema(record: DocumentRecord, qa_pair_count: int = 0) -> Document:
    """Map a structure-store document record to the API Document schema.

    Args:
        record: The structure-store document record.
        qa_pair_count: Generated Q&A pairs already stored for the document.

    Returns:
        The corresponding :class:`Document` response model.
    """
    return Document(
        doc_id=record.doc_id,
        title=record.title,
        total_pages=record.total_pages,
        domain=record.domain,
        residency_region=record.residency_region,  # type: ignore[arg-type]
        fallback_only=record.fallback_only,
        created_at=record.created_at,
        qa_pair_count=qa_pair_count,
    )


def _to_toc_entry(section: SectionRecord) -> TocEntry:
    """Map a structure-store section record to a TocEntry.

    Args:
        section: The structure-store section record.

    Returns:
        The corresponding :class:`TocEntry`.
    """
    return TocEntry(
        section_id=section.section_id,
        level=section.level,
        title=section.title or "",
        page_start=section.page_start,
        page_end=section.page_end,
        summary=section.summary,
    )


async def _qa_pair_counts(tenant_id: str, doc_ids: list[str]) -> dict[str, int]:
    """Fetch generated Q&A pair counts per document, off the event loop.

    The badge is an enrichment: when the pair store is unreachable the listing
    degrades to zero rather than failing the whole document page.

    Args:
        tenant_id: Caller tenant (IDOR isolation key).
        doc_ids: Documents to count.

    Returns:
        A ``doc_id -> pair count`` map (empty when the store is unavailable).
    """
    if not doc_ids:
        return {}
    try:
        qa_store = get_qa_pair_store()
    except ProblemException:
        # No database configured (dev/test without a DSN): the badge degrades.
        return {}
    try:
        return await anyio.to_thread.run_sync(
            qa_store.qa_pair_counts, tenant_id, list(doc_ids)
        )
    except DependencyUnavailable:
        return {}


@router.post(
    "/ingest-stream",
    operation_id="ingestDocumentStream",
    response_class=StreamingResponse,
)
async def ingest_document_stream(
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=300),
    domain: str | None = Form(default=None, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$"),
    no_retention: bool = Form(default=False),
    residency_region: str = Form(default="GLOBAL"),
    ocr: bool = Form(default=False),
    force_reingest: bool = Form(default=False),
    pdf_password: str | None = Form(default=None, max_length=128),
    principal: Principal = Depends(rate_limit()),
    ingestor: Ingestor = Depends(get_ingestor),
) -> StreamingResponse:
    """Upload and ingest a PDF or Word document, streaming pipeline progress.

    Same contract as ``ingestDocument`` (validation, idempotency, errors) but
    the client watches the pipeline live: ``progress`` events for each stage
    (parse/toc/sections/embedding/indexing/qa_dataset), then one ``final``
    event carrying the ingest result, or one ``error`` event with the problem
    code (the stream has already started, so errors travel in-band).

    Args:
        file: The uploaded file (PDF or Word; the bytes decide the format).
        title: Optional human title (the document's own metadata title is used
            when omitted).
        domain: Optional domain label.
        no_retention: Purge artifacts after processing (FR-027).
        residency_region: Data-residency region (FR-028).
        ocr: Force OCR fallback (Scenario C, FR-017).
        force_reingest: Re-run the pipeline even when the hash exists.
        pdf_password: Optional password for a password-protected PDF; used only
            in-memory during parsing, never persisted or logged.
        principal: The authenticated, rate-limited caller.
        ingestor: The ingestion pipeline (must support streaming).

    Returns:
        A :class:`StreamingResponse` of ``text/event-stream`` frames.
    """
    stream_method = getattr(ingestor, "ingest_document_stream", None)
    if stream_method is None:
        raise service_unavailable(
            "The configured ingestor does not support streaming ingestion."
        )
    if not _declared_type_is_uploadable(file.content_type):
        raise unsupported_media_type(UNSUPPORTED_UPLOAD_DETAIL)
    if residency_region not in _RESIDENCY_REGIONS:
        raise validation_error(
            errors=[{"field": "residency_region", "message": "must be IN, EU, US, or GLOBAL"}]
        )
    try:
        content = await _read_capped(file, get_settings().max_upload_bytes)
    except ProblemException:
        raise
    if not content:
        raise validation_error(errors=[{"field": "file", "message": "file is empty"}])
    _reject_unsupported_upload(content)

    async def event_stream() -> AsyncIterator[bytes]:
        async for event in stream_method(
            tenant_id=principal.tenant_id,
            content=content,
            filename=file.filename or "upload.pdf",
            title=title,
            domain=domain,
            no_retention=no_retention,
            residency_region=residency_region,
            ocr=ocr,
            force_reingest=force_reingest,
            pdf_password=pdf_password,
        ):
            yield f"event: {event['event']}\ndata: {json.dumps(event, default=str)}\n\n".encode()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post(
    "",
    operation_id="ingestDocument",
    response_model=IngestResponse,
    response_model_exclude_none=True,
)
async def ingest_document(
    response: Response,
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=300),
    domain: str | None = Form(default=None, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$"),
    no_retention: bool = Form(default=False),
    residency_region: str = Form(default="GLOBAL"),
    ocr: bool = Form(default=False),
    force_reingest: bool = Form(default=False),
    pdf_password: str | None = Form(default=None, max_length=128),
    principal: Principal = Depends(rate_limit()),
    ingestor: Ingestor = Depends(get_ingestor),
) -> IngestResponse:
    """Upload and ingest a PDF or Word document (parse -> TOC -> chunk -> embed -> index).

    Idempotent on content hash: identical content reuses the existing doc_id
    and returns 200 instead of 201 (AGREED CONTRACT backend <-> data-engineer).

    Args:
        response: The response whose status is set to 201/200.
        file: The uploaded file (PDF, .docx, or .doc where a converter exists).
        title: Optional human title.
        domain: Optional domain label.
        no_retention: Purge artifacts after processing (FR-027).
        residency_region: Data-residency region (FR-028).
        ocr: Force OCR fallback (Scenario C, FR-017).
        pdf_password: Optional password for a password-protected PDF. Used
            only to authenticate the document in memory during parsing; it is
            never persisted, logged, or echoed back.
        principal: The authenticated, rate-limited caller.
        ingestor: The ingestion pipeline.

    Returns:
        An :class:`IngestResponse` with the doc_id, TOC, and dedup flag.

    Raises:
        ProblemException: 415 for an upload that is not a PDF or Word document
            (including a legacy .doc with no converter installed); 422 for an
            invalid residency region; 503 when ingestion is unreachable.
    """
    if not _declared_type_is_uploadable(file.content_type):
        raise unsupported_media_type(UNSUPPORTED_UPLOAD_DETAIL)
    if residency_region not in _RESIDENCY_REGIONS:
        raise validation_error(
            errors=[{"field": "residency_region", "message": "must be IN, EU, US, or GLOBAL"}]
        )

    content = await _read_capped(file, get_settings().max_upload_bytes)
    if not content:
        raise validation_error(errors=[{"field": "file", "message": "file is empty"}])
    _reject_unsupported_upload(content)

    try:
        raw_name = file.filename or "upload.pdf"
        safe_name = (
            re.sub(r"[^A-Za-z0-9._\-]", "_", os.path.basename(raw_name))[:255]
            or "upload.pdf"
        )
        outcome = await ingestor.ingest_document(
            tenant_id=principal.tenant_id,
            content=content,
            filename=safe_name,
            title=title,
            domain=domain,
            no_retention=no_retention,
            residency_region=residency_region,
            ocr=ocr,
            force_reingest=force_reingest,
            pdf_password=pdf_password,
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Ingestion dependency unavailable.") from exc

    response.status_code = (
        status.HTTP_200_OK if outcome.deduplicated else status.HTTP_201_CREATED
    )
    if not outcome.deduplicated:
        response.headers["Location"] = f"/v1/documents/{outcome.doc_id}"

    return IngestResponse(
        doc_id=outcome.doc_id,
        title=outcome.title,
        total_pages=outcome.total_pages,
        toc=[_to_toc_entry(section) for section in outcome.toc],
        ingest_status=outcome.ingest_status,  # type: ignore[arg-type]
        deduplicated=outcome.deduplicated,
        qa_pairs_generated=outcome.qa_pairs_generated,
    )


@router.get(
    "",
    operation_id="listDocuments",
    response_model=DocumentListResponse,
    response_model_exclude_none=True,
)
async def list_documents(
    # le=10_000 prevents OFFSET amplification attacks
    page: int = Query(default=1, ge=1, le=10_000),
    page_size: int = Query(default=20, ge=1, le=100),
    domain: str | None = Query(default=None, max_length=100, pattern=r"^[a-zA-Z0-9._-]+$"),
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
) -> DocumentListResponse:
    """List the caller's documents (tenant-scoped, paginated).

    Args:
        page: 1-based page number.
        page_size: Items per page (1..100).
        domain: Optional domain filter.
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store.

    Returns:
        A :class:`DocumentListResponse` page plus pagination metadata.
    """
    try:
        records, total_count = await store.list_documents(
            principal.tenant_id, page, page_size, domain
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "Document store unavailable."
        ) from exc
    total_pages = math.ceil(total_count / page_size) if page_size else 0
    if page > 1 and total_count == 0:
        raise validation_error(
            detail=f"No documents found. Cannot retrieve page {page}.",
            errors=[{"field": "page", "message": "no documents available"}],
        )
    elif page > max(1, total_pages):
        raise validation_error(
            detail=f"Page {page} exceeds available pages (total={total_pages}).",
            errors=[{"field": "page", "message": f"must be <= {total_pages}"}],
        )
    qa_counts = await _qa_pair_counts(
        principal.tenant_id, [record.doc_id for record in records]
    )
    return DocumentListResponse(
        data=[
            _to_document_schema(record, qa_counts.get(record.doc_id, 0))
            for record in records
        ],
        pagination=Pagination(
            page=page,
            page_size=page_size,
            total_count=total_count,
            total_pages=total_pages,
        ),
    )


@router.get(
    "/{doc_id}",
    operation_id="getDocument",
    response_model=Document,
    response_model_exclude_none=True,
)
async def get_document(
    doc_id: _DocumentIdPath,
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
) -> Document:
    """Retrieve metadata for a document the caller owns (IDOR-guarded).

    Args:
        doc_id: The document identifier.
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store.

    Returns:
        The :class:`Document` metadata.

    Raises:
        ProblemException: 404 when the document is absent for the tenant
            (cross-tenant access resolves to not-found, not a leak).
    """
    try:
        record = await store.get_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "Document store unavailable."
        ) from exc
    if record is None:
        raise document_not_found()
    counts = await _qa_pair_counts(principal.tenant_id, [doc_id])
    return _to_document_schema(record, counts.get(doc_id, 0))


@router.get(
    "/{doc_id}/qa-dataset",
    operation_id="getDocumentQaDataset",
    response_model=QaDatasetResponse,
    response_model_exclude_none=True,
)
async def get_document_qa_dataset(
    doc_id: _DocumentIdPath,
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
    qa_store: QaQueryStore = Depends(get_qa_pair_store),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> QaDatasetResponse:
    """Return the document's generated self-study Q&A dataset (STORY-039).

    Args:
        doc_id: The document identifier.
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store (ownership guard).
        qa_store: The Q&A pair store.
        limit: Page size (1..500).
        offset: Page offset.

    Returns:
        A :class:`QaDatasetResponse` with the pairs ordered by page.

    Raises:
        ProblemException: 404 when the document is absent for the tenant
            (cross-tenant access resolves to not-found, not a leak); 503 when
            the pair store is unreachable.
    """
    try:
        record = await store.get_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Document store unavailable.") from exc
    if record is None:
        raise document_not_found()
    total = await anyio.to_thread.run_sync(
        functools.partial(qa_store.qa_pair_counts, principal.tenant_id, [doc_id])
    )
    rows = await anyio.to_thread.run_sync(
        functools.partial(
            qa_store.list_qa_pairs,
            principal.tenant_id,
            doc_id,
            limit=limit,
            offset=offset,
        )
    )
    return QaDatasetResponse(
        document_id=doc_id,
        total_count=int(total.get(doc_id, 0)),
        data=[
            QaPairEntry(
                qa_id=row.qa_id,
                section_id=row.section_id,
                page=row.page,
                question=row.question,
                answer=row.answer,
                question_type=row.question_type,  # type: ignore[arg-type]
                options=list(row.options) if row.options is not None else None,
                answer_index=row.answer_index,
            )
            for row in rows
        ],
    )


@router.get(
    "/{doc_id}/toc",
    operation_id="getDocumentToc",
    response_model=TocResponse,
)
async def get_document_toc(
    doc_id: _DocumentIdPath,
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
) -> TocResponse:
    """Return the document's table of contents (tenant-scoped).

    Args:
        doc_id: The document identifier.
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store.

    Returns:
        A :class:`TocResponse`; ``toc`` is empty and ``fallback_only`` is True
        for Scenario-C documents with no usable structure.

    Raises:
        ProblemException: 404 when the document is absent for the tenant.
    """
    try:
        record, sections = await asyncio.gather(
            store.get_document(principal.tenant_id, doc_id),
            store.get_sections(principal.tenant_id, doc_id),
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "Document store unavailable."
        ) from exc
    if record is None:
        raise document_not_found()
    return TocResponse(
        document_id=doc_id,
        fallback_only=record.fallback_only,
        toc=[_to_toc_entry(section) for section in sections],
    )


@router.delete(
    "/{doc_id}",
    operation_id="deleteDocument",
    tags=["Compliance"],
    response_model=ErasureReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    response_model_exclude_none=True,
)
async def delete_document(
    doc_id: _DocumentIdPath,
    principal: Principal = Depends(rate_limit(sensitive=True)),
    store: DocumentStore = Depends(get_document_store),
) -> ErasureReceipt:
    """Erase a document and all derived data (DPDP right to erasure, FR-025).

    Tombstones the document (immediately invisible) and enqueues the erasure
    outbox for the reconciliation sweep (OAQ-2). Idempotent: a second delete of
    an already-erased document returns 404.

    Args:
        doc_id: The document identifier.
        principal: The authenticated caller (tighter sensitive rate limit).
        store: Tenant-scoped document store.

    Returns:
        A 202 :class:`ErasureReceipt`.

    Raises:
        ProblemException: 404 when the document is absent for the tenant;
            503 (retryable) when the structure store is down (ADV-002).
    """
    try:
        erased = await store.tombstone_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "The structure store is unreachable; retry the erasure."
        ) from exc

    if not erased:
        raise document_not_found()

    return ErasureReceipt(doc_id=doc_id, erased=True, accepted_at=_now_iso())


@router.get(
    "/{doc_id}/data",
    operation_id="exportDocumentData",
    tags=["Compliance"],
    response_model=DataAccessExport,
    response_model_exclude_none=True,
)
async def export_document_data(
    doc_id: _DocumentIdPath,
    principal: Principal = Depends(rate_limit(sensitive=True)),
    store: DocumentStore = Depends(get_document_store),
    qa_store: QaQueryStore = Depends(get_qa_pair_store),
    quiz_store: QuizSessionStore = Depends(get_quiz_session_store),
) -> DataAccessExport:
    """Export the personal data held for a document (DPDP access, STORY-034).

    Returns the caller's own document data plus an inventory of the x-pii
    annotated FIELD NAMES held for the document (FR-029) - never PII values
    baked into code, and never another tenant's data (IDOR-guarded).

    Args:
        doc_id: The document identifier.
        principal: The authenticated caller (tighter sensitive rate limit).
        store: Tenant-scoped document store.

    Returns:
        A :class:`DataAccessExport` with document, sections, and pii_fields.

    Raises:
        ProblemException: 404 when the document is absent for the tenant.
    """
    try:
        record, sections = await asyncio.gather(
            store.get_document(principal.tenant_id, doc_id),
            store.get_sections(principal.tenant_id, doc_id),
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "Document store unavailable."
        ) from exc
    if record is None:
        raise document_not_found()
    try:
        pairs, attempts = await asyncio.gather(
            anyio.to_thread.run_sync(
                functools.partial(qa_store.list_qa_pairs, principal.tenant_id, doc_id)
            ),
            anyio.to_thread.run_sync(
                functools.partial(
                    quiz_store.list_completed_sessions, principal.tenant_id, doc_id
                )
            ),
        )
    except DependencyUnavailable:
        # The export is a core DPDP access right: a derived-content store being
        # down must not block the caller's own document data - omit the
        # optional study sections instead of failing the whole export.
        pairs, attempts = [], []
    return DataAccessExport(
        doc_id=doc_id,
        generated_at=_now_iso(),
        document=_to_document_schema(record),
        sections=[_to_toc_entry(section) for section in sections],
        pii_fields=build_pii_inventory(record, sections),
        qa_pairs=[
            QaPairEntry(
                qa_id=row.qa_id,
                section_id=row.section_id,
                page=row.page,
                question=row.question,
                answer=row.answer,
                question_type=row.question_type,  # type: ignore[arg-type]
                options=list(row.options) if row.options is not None else None,
                answer_index=row.answer_index,
            )
            for row in pairs
        ]
        or None,
        quiz_attempts=[
            QuizAttempt(
                session_id=str(row["session_id"]),
                score=int(row["score"]) if isinstance(row["score"], int) else None,
                total=int(row["total"]) if isinstance(row["total"], int) else 0,
                created_at=row["created_at"],  # type: ignore[arg-type]
            )
            for row in attempts
        ]
        or None,
    )


_QUIZ_TTL_SECONDS = 3600
"""A quiz session stays submittable for one hour after it starts."""


def _quiz_already_graded() -> ProblemException:
    """Build a 409 QUIZ_ALREADY_GRADED problem."""
    return ProblemException(
        status_code=status.HTTP_409_CONFLICT,
        code="QUIZ_ALREADY_GRADED",
        title="Conflict",
        detail="This quiz was already submitted.",
        problem_type="quiz-already-graded",
    )


@router.post(
    "/{doc_id}/quiz",
    operation_id="startDocumentQuiz",
    response_model=QuizStartResponse,
    response_model_exclude_none=True,
    status_code=201,
)
async def start_document_quiz(
    doc_id: _DocumentIdPath,
    count: int = Query(default=10, ge=1, le=20),
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
    qa_store: QaQueryStore = Depends(get_qa_pair_store),
    quiz_store: QuizSessionStore = Depends(get_quiz_session_store),
) -> QuizStartResponse:
    """Start a quiz session over the document's MCQ dataset (STORY-042).

    Samples ``count`` MCQ pairs at random and records them server-side. The
    response carries questions + options but never the correct answers -
    grading happens server-side on submit, so the client cannot read the key.

    Args:
        doc_id: The document identifier.
        count: How many questions to sample (1..20).
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store (ownership guard).
        qa_store: The Q&A pair store.
        quiz_store: The quiz session store.

    Returns:
        A :class:`QuizStartResponse` with the sampled questions.

    Raises:
        ProblemException: 404 when the document or its MCQ dataset is absent
            for the tenant; 503 when a store is unreachable.
    """
    try:
        record = await store.get_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Document store unavailable.") from exc
    if record is None:
        raise document_not_found()
    rows = await anyio.to_thread.run_sync(
        functools.partial(qa_store.list_qa_pairs, principal.tenant_id, doc_id)
    )
    mcq_rows = [row for row in rows if row.question_type == "mcq" and row.options]
    if not mcq_rows:
        raise document_not_found(
            "This document has no multiple-choice study questions yet."
        )
    # SystemRandom keeps the sampling unpredictable (and Bandit-clean).
    sampled = secrets.SystemRandom().sample(mcq_rows, min(count, len(mcq_rows)))
    section_index = {
        section.section_id: section
        for section in await store.get_sections(principal.tenant_id, doc_id)
    }
    questions: list[QuizQuestion] = []
    for row in sampled:
        # Skip sampled pairs whose section vanished (defensive; qa_pairs are
        # generated from persisted sections).
        if row.section_id not in section_index:
            continue
        questions.append(
            QuizQuestion(
                question_id=row.qa_id,
                question=row.question,
                options=list(row.options or ()),
                section_id=row.section_id,
                page=row.page,
            )
        )
    if not questions:
        raise document_not_found("This document's quiz sections are unavailable.")
    session_id = await anyio.to_thread.run_sync(
        functools.partial(
            quiz_store.create_session,
            principal.tenant_id,
            doc_id,
            [q.question_id for q in questions],
            _QUIZ_TTL_SECONDS,
        )
    )
    return QuizStartResponse(
        session_id=session_id,
        document_id=doc_id,
        total=len(questions),
        expires_in_seconds=_QUIZ_TTL_SECONDS,
        questions=questions,
    )


@router.post(
    "/{doc_id}/quiz/{session_id}/submit",
    operation_id="submitDocumentQuiz",
    response_model=QuizResultResponse,
    response_model_exclude_none=True,
)
async def submit_document_quiz(
    doc_id: _DocumentIdPath,
    session_id: str,
    submission: QuizSubmitRequest,
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
    qa_store: QaQueryStore = Depends(get_qa_pair_store),
    quiz_store: QuizSessionStore = Depends(get_quiz_session_store),
) -> QuizResultResponse:
    """Grade a quiz session server-side and reveal the answers (STORY-042).

    Args:
        doc_id: The document identifier.
        session_id: The session returned by startDocumentQuiz.
        submission: The caller's chosen option per question.
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store (ownership guard).
        qa_store: The Q&A pair store.
        quiz_store: The quiz session store.

    Returns:
        A :class:`QuizResultResponse` with the score, per-question outcomes
        and section citations.

    Raises:
        ProblemException: 404 for an unknown/expired session (never leaks
            whether a session id exists for another tenant); 409 when the
            session was already graded.
    """
    try:
        record = await store.get_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Document store unavailable.") from exc
    if record is None:
        raise document_not_found()
    session_doc, question_ids, completed, expired = await anyio.to_thread.run_sync(
        functools.partial(quiz_store.load_session, principal.tenant_id, session_id)
    )
    if session_doc != doc_id or expired:
        # A session from another document/tenant or an expired one is uniformly
        # "not found" - no state distinction to probe with.
        raise document_not_found("No such quiz session for this document.")
    if completed:
        raise _quiz_already_graded()
    pairs = await anyio.to_thread.run_sync(
        functools.partial(qa_store.list_qa_pairs, principal.tenant_id, doc_id)
    )
    by_id = {row.qa_id: row for row in pairs}
    section_index = {
        section.section_id: section
        for section in await store.get_sections(principal.tenant_id, doc_id)
    }
    chosen_by_id = {answer.question_id: answer.choice for answer in submission.answers}
    results: list[QuizResultItem] = []
    score = 0
    for question_id in question_ids:
        row = by_id.get(question_id)
        if row is None or not row.options or row.answer_index is None:
            # The pair was purged mid-session (erasure) - drop it from grading.
            continue
        chosen = chosen_by_id.get(question_id)
        section = section_index.get(row.section_id)
        citation = QuizCitation(
            section_id=row.section_id,
            title=section.title if section and section.title else "Section",
            page_start=section.page_start if section else row.page,
            page_end=section.page_end if section else row.page,
        )
        is_correct = chosen is not None and chosen == row.answer_index
        if is_correct:
            score += 1
        results.append(
            QuizResultItem(
                question_id=question_id,
                question=row.question,
                chosen=chosen if chosen is not None else 0,
                correct=is_correct,
                correct_index=row.answer_index,
                correct_option=list(row.options)[row.answer_index],
                citation=citation,
            )
        )
    if not results:
        raise document_not_found("This quiz's questions are no longer available.")
    await anyio.to_thread.run_sync(
        functools.partial(
            quiz_store.complete_session, principal.tenant_id, session_id, score
        )
    )
    return QuizResultResponse(
        session_id=session_id,
        document_id=doc_id,
        score=score,
        total=len(results),
        results=results,
    )


@router.get(
    "/{doc_id}/quiz/history",
    operation_id="getDocumentQuizHistory",
    response_model=QuizHistoryResponse,
    response_model_exclude_none=True,
)
async def get_document_quiz_history(
    doc_id: _DocumentIdPath,
    limit: int = Query(default=20, ge=1, le=50),
    principal: Principal = Depends(rate_limit()),
    store: DocumentStore = Depends(get_document_store),
    quiz_store: QuizSessionStore = Depends(get_quiz_session_store),
) -> QuizHistoryResponse:
    """List a document's graded quiz attempts, newest first (STORY-042).

    Args:
        doc_id: The document identifier.
        limit: Page size ceiling (1..50).
        principal: The authenticated, rate-limited caller.
        store: Tenant-scoped document store (ownership guard).
        quiz_store: The quiz session store.

    Returns:
        A :class:`QuizHistoryResponse` with the attempts and best score.

    Raises:
        ProblemException: 404 when the document is absent for the tenant;
            503 when a store is unreachable.
    """
    try:
        record = await store.get_document(principal.tenant_id, doc_id)
    except DependencyUnavailable as exc:
        raise service_unavailable(str(exc) or "Document store unavailable.") from exc
    if record is None:
        raise document_not_found()
    rows = await anyio.to_thread.run_sync(
        functools.partial(
            quiz_store.list_completed_sessions,
            principal.tenant_id,
            doc_id,
            limit=limit,
        )
    )
    attempts = [
        QuizAttempt(
            session_id=str(row["session_id"]),
            score=int(row["score"]) if isinstance(row["score"], int) else None,
            total=int(row["total"]) if isinstance(row["total"], int) else 0,
            created_at=row["created_at"],  # type: ignore[arg-type]
        )
        for row in rows
    ]
    scores = [attempt.score for attempt in attempts if attempt.score is not None]
    return QuizHistoryResponse(
        document_id=doc_id,
        attempts=attempts,
        best_score=max(scores) if scores else None,
    )
