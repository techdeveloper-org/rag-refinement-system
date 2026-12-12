"""Ingestion worker: claim a job, ingest the file, notify the tenant.

Run with ``python -m backend.worker`` (see ``backend/worker/__main__.py``). The
worker is deliberately dumb about scheduling: it claims one job, finishes it, then
asks for the next. Scale by running more workers (``SKIP LOCKED`` makes that safe).

Failure handling:
    * ingestion errors are recorded against the job and retried with backoff while
      ``attempts < max_attempts``;
    * a poison job ends ``failed`` with its error visible on ``GET /v1/jobs/{id}``;
    * the tenant webhook is called with an HMAC signature over the body, never
      inside the ingestion transaction, and a webhook failure never fails the job.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

from backend.app.jobs.queue import JobQueue, JobRecord, get_job_queue
from backend.app.jobs.webhook import WebhookRejected, send_webhook

__all__ = ["Worker", "run_once", "run_forever"]

_log = logging.getLogger(__name__)


class Worker:
    """Executes claimed ingestion jobs.

    Args:
        queue: Job queue.
        ingestor: The ingestion service (``PipelineIngestor`` or a fake).
        worker_id: Stable identity recorded on claimed rows.
        poll_interval: Seconds to sleep when the queue is empty.
    """

    def __init__(
        self,
        queue: JobQueue | None = None,
        ingestor: Any | None = None,
        *,
        worker_id: str | None = None,
        poll_interval: float = 2.0,
    ) -> None:
        self._queue = queue or get_job_queue()
        self._ingestor = ingestor
        host = os.uname().nodename if hasattr(os, "uname") else "local"
        self._worker_id = worker_id or f"{host}:{os.getpid()}"
        self._poll_interval = poll_interval

    @property
    def ingestor(self) -> Any:
        """Return the ingestor, building the production one on first use."""
        if self._ingestor is None:
            from backend.app.api.dependencies import get_ingestor

            self._ingestor = get_ingestor()
        return self._ingestor

    @property
    def queue(self) -> JobQueue:
        """Return the job queue."""
        return self._queue

    async def process(self, job: JobRecord) -> str:
        """Run one claimed job to completion.

        Args:
            job: The claimed job row.

        Returns:
            The final status (``succeeded`` or ``failed``/``queued``).
        """
        started = time.perf_counter()
        try:
            self._queue.progress(job.job_id, percent=10, stage="reading")
            data = self._read_payload(job)
            self._queue.progress(job.job_id, percent=30, stage="parsing")
            outcome = await self.ingestor.ingest_document(
                tenant_id=job.tenant_id,
                content=data,
                filename=job.filename or "upload.pdf",
                title=None,
                domain=None,
                no_retention=False,
                residency_region="GLOBAL",
                ocr=False,
            )
            self._queue.progress(job.job_id, percent=90, stage="indexing")
            result = {
                "doc_id": getattr(outcome, "doc_id", None),
                "page_count": getattr(outcome, "page_count", None),
                "sections": len(getattr(outcome, "toc", []) or []),
                "elapsed_ms": int((time.perf_counter() - started) * 1000),
            }
            doc_id = str(result["doc_id"] or "")
            self._queue.succeed(job.job_id, doc_id=doc_id, result=result)
            await self._notify(job, "document.ingested", result)
            return "succeeded"
        except Exception as exc:  # noqa: BLE001 - recorded on the job
            status = self._queue.fail(job.job_id, f"{type(exc).__name__}: {exc}"[:500])
            _log.warning("job %s failed (%s): %s", job.job_id, status, type(exc).__name__)
            if status == "failed":
                await self._notify(
                    job,
                    "document.failed",
                    {"error": f"{type(exc).__name__}", "job_id": job.job_id},
                )
            return status

    def _read_payload(self, job: JobRecord) -> bytes:
        """Read the uploaded bytes referenced by the job.

        The deployment stores raw uploads on a local spool volume
        (``UPLOAD_SPOOL_DIR``) and the job carries that path. Object storage is the
        drop-in replacement: only this method changes (see HANDOFF item on
        object storage).

        Args:
            job: The claimed job.

        Returns:
            The file bytes.

        Raises:
            FileNotFoundError: When the spool file is gone, so the job retries - the
                correct behaviour for a transient mount problem.
        """
        if not job.payload_ref:
            raise FileNotFoundError("job has no payload reference")
        with Path(job.payload_ref).open("rb") as handle:
            return handle.read()

    async def _notify(self, job: JobRecord, event: str, payload: dict[str, Any]) -> None:
        """Deliver the tenant webhook for a finished job (best effort).

        Args:
            job: The job.
            event: Event name (``document.ingested`` / ``document.failed``).
            payload: Event body.
        """
        if not job.webhook_url:
            return
        secret = os.environ.get("WEBHOOK_SIGNING_SECRET", "")
        if not secret:
            _log.warning("WEBHOOK_SIGNING_SECRET is unset; skipping webhook delivery")
            return
        try:
            await send_webhook(
                job.webhook_url,
                {"event": event, "job_id": job.job_id, "data": payload},
                secret,
            )
        except WebhookRejected:
            _log.warning("webhook URL rejected by the SSRF guard for job %s", job.job_id)
        except Exception:  # noqa: BLE001 - delivery must never fail the job
            _log.warning("webhook delivery failed for job %s", job.job_id, exc_info=True)

async def run_once(worker: Worker) -> bool:
    """Claim and process at most one job.

    Args:
        worker: The worker.

    Returns:
        True when a job was processed.
    """
    job = worker.queue.claim(worker._worker_id)  # noqa: SLF001
    if job is None:
        return False
    await worker.process(job)
    return True


async def run_forever(worker: Worker, *, idle_exit_after: int | None = None) -> int:
    """Poll the queue until interrupted.

    Args:
        worker: The worker.
        idle_exit_after: Exit after this many consecutive empty polls (tests/CI).

    Returns:
        Number of jobs processed.
    """
    processed = 0
    empty = 0
    while True:
        did_work = await run_once(worker)
        if did_work:
            processed += 1
            empty = 0
            continue
        empty += 1
        if idle_exit_after is not None and empty >= idle_exit_after:
            return processed
        await asyncio.sleep(worker._poll_interval)  # noqa: SLF001
