"""Asynchronous ingestion job endpoints (Phase 5.1, ADR-0001).

``POST /v1/jobs`` accepts a file, spools it, enqueues a job and returns 202 with a
job id. ``GET /v1/jobs/{id}`` reports queued/running/succeeded/failed with progress
and the produced ``doc_id``. Small files can still use the synchronous
``POST /v1/documents`` for backward compatibility.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Header, Response, UploadFile, status

from backend.app.api.accounts import ProblemDetail
from backend.app.errors import ProblemException, payload_too_large, unsupported_media_type
from backend.app.jobs.queue import JobRecord, get_job_queue
from backend.app.jobs.webhook import is_safe_webhook_url
from backend.app.security.auth import Principal, require_principal
from backend.app.settings import get_settings

__all__ = ["router", "spool_bytes"]

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["jobs"])

_ALLOWED_SUFFIXES = {".pdf", ".docx", ".doc"}


def spool_bytes(data: bytes, job_id: str, suffix: str) -> str:
    """Write an upload to the spool directory and return its path.

    Args:
        data: Raw bytes.
        job_id: Job id used in the filename (no user-controlled characters).
        suffix: File suffix including the dot.

    Returns:
        Absolute path to the spooled file.
    """
    spool_dir = Path(os.environ.get("UPLOAD_SPOOL_DIR", ".local/uploads"))
    spool_dir.mkdir(parents=True, exist_ok=True)
    path = spool_dir / f"{job_id}{suffix}"
    path.write_bytes(data)
    return str(path.resolve())


class JobResponse(dict):
    """Job state (dict subclass so the OpenAPI schema stays a plain object)."""


def _to_response(job: JobRecord) -> dict[str, Any]:
    """Return the public job body."""
    return job.to_dict()


@router.post(
    "/jobs",
    status_code=status.HTTP_202_ACCEPTED,
    responses={413: {"model": ProblemDetail}, 415: {"model": ProblemDetail}},
    summary="Upload a document for asynchronous ingestion",
)
async def create_job(
    principal: Annotated[Principal, Depends(require_principal)],
    file: Annotated[UploadFile, File(description="PDF, DOCX or DOC")],
    webhook_url: Annotated[str | None, Form()] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> dict[str, Any]:
    """Spool an upload and enqueue an ingestion job.

    Args:
        principal: Authenticated caller (tenant scope).
        file: The uploaded document.
        webhook_url: Optional tenant callback for ``document.ingested``.
        idempotency_key: Optional stable key so a retried upload reuses the job.

    Returns:
        ``{"job_id": ..., "status": "queued", "poll": "/v1/jobs/<id>"}``.
    """
    settings = get_settings()
    name = file.filename or "upload.pdf"
    suffix = Path(name).suffix.lower()
    if suffix not in _ALLOWED_SUFFIXES:
        raise unsupported_media_type("only PDF, DOCX and DOC uploads are supported")
    data = await file.read()
    if len(data) > settings.max_upload_bytes:
        raise payload_too_large(
            f"upload exceeds the {settings.max_upload_bytes} byte limit"
        )
    if not data:
        raise ProblemException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="EMPTY_UPLOAD",
            title="Unprocessable Entity",
            detail="the uploaded file is empty",
        )
    if webhook_url and not is_safe_webhook_url(webhook_url):
        raise ProblemException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            code="INVALID_WEBHOOK_URL",
            title="Unprocessable Entity",
            detail="webhook_url must be a public http(s) endpoint",
        )
    job_id = f"job_{uuid.uuid4().hex[:20]}"
    payload_ref = spool_bytes(data, job_id, suffix)
    queue = get_job_queue()
    job = queue.enqueue(
        tenant_id=principal.tenant_id,
        filename=name,
        payload_ref=payload_ref,
        webhook_url=webhook_url,
        idempotency_key=idempotency_key,
    )
    _log.info(
        "ingestion job queued job_id=%s tenant=%s bytes=%s",
        job.job_id,
        principal.tenant_id,
        len(data),
    )
    return {"job_id": job.job_id, "status": job.status, "poll": f"/v1/jobs/{job.job_id}"}


@router.get(
    "/jobs/{job_id}",
    summary="Fetch an ingestion job's state",
    responses={404: {"model": ProblemDetail}},
)
def get_job(
    job_id: str, principal: Annotated[Principal, Depends(require_principal)]
) -> dict[str, Any]:
    """Return one job, scoped to the caller's tenant.

    Args:
        job_id: The job.
        principal: Authenticated caller.

    Returns:
        The job state.
    """
    job = get_job_queue().get(principal.tenant_id, job_id)
    if job is None:
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="JOB_NOT_FOUND",
            title="Not Found",
            detail="no such job for this organization",
        )
    return _to_response(job)


@router.get("/jobs", summary="List recent ingestion jobs")
def list_jobs(
    principal: Annotated[Principal, Depends(require_principal)],
    limit: int = 50,
) -> list[dict[str, Any]]:
    """List the tenant's recent jobs.

    Args:
        principal: Authenticated caller.
        limit: Maximum rows.

    Returns:
        Jobs, newest first.
    """
    jobs = get_job_queue().list_for_tenant(principal.tenant_id, limit=min(max(limit, 1), 200))
    return [_to_response(job) for job in jobs]


@router.delete(
    "/jobs/{job_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Cancel a queued job",
)
def cancel_job(
    job_id: str, principal: Annotated[Principal, Depends(require_principal)]
) -> Response:
    """Cancel a queued job.

    Args:
        job_id: The job.
        principal: Authenticated caller.

    Returns:
        An empty body on success.
    """
    if not get_job_queue().cancel(principal.tenant_id, job_id):
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="JOB_NOT_CANCELABLE",
            title="Not Found",
            detail="no cancelable job with that id in this organization",
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
