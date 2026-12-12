"""Postgres-backed job queue (``FOR UPDATE SKIP LOCKED``).

Why Postgres (ADR-0001):
    * it is already a hard dependency and already holds the erasure outbox;
    * ``SKIP LOCKED`` gives exactly-once *claiming* with at-least-once execution,
      which is what a worker needs;
    * the job row and its quota debit commit together, so a crash cannot charge for
      work that never happened or work twice for the same job.

Retries: a failed job increments ``attempts`` and returns to ``queued`` until
``max_attempts`` is reached, then becomes ``failed`` with the error stored (a
"poison job" stays visible instead of looping forever).
"""

from __future__ import annotations

import datetime as _dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from db.saas_models import IngestionJob
from sqlalchemy import select, update
from sqlalchemy.engine import Engine

from backend.app.accounts.store import AccountsStore, get_accounts_store

__all__ = ["JobQueue", "JobRecord", "get_job_queue"]

_log = logging.getLogger(__name__)


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


@dataclass(frozen=True)
class JobRecord:
    """A customer-visible job state."""

    job_id: str
    tenant_id: str
    status: str
    progress: int
    stage: str | None
    doc_id: str | None
    filename: str | None
    error: str | None
    attempts: int
    created_at: _dt.datetime
    finished_at: _dt.datetime | None
    result: dict[str, Any] | None
    payload_ref: str | None = None
    webhook_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the API shape of the job."""
        return {
            "job_id": self.job_id,
            "status": self.status,
            "progress": self.progress,
            "stage": self.stage,
            "doc_id": self.doc_id,
            "filename": self.filename,
            "error": self.error,
            "attempts": self.attempts,
            "created_at": self.created_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "result": self.result,
        }


class JobQueue:
    """Create, claim and finish ingestion jobs.

    Args:
        store: Accounts store (owns the engine and session factory).
    """

    def __init__(self, store: AccountsStore | None = None) -> None:
        self._store = store or get_accounts_store()

    @property
    def engine(self) -> Engine:
        """Return the underlying engine (workers use it for raw SQL)."""
        return self._store._engine  # noqa: SLF001 - same package

    def enqueue(
        self,
        *,
        tenant_id: str,
        filename: str,
        payload_ref: str,
        webhook_url: str | None = None,
        idempotency_key: str | None = None,
    ) -> JobRecord:
        """Insert a queued job.

        Args:
            tenant_id: Owning tenant.
            filename: Original filename (structural metadata only).
            payload_ref: Where the worker can fetch the bytes.
            webhook_url: Optional per-tenant callback URL.
            idempotency_key: Stable key so a retried upload reuses the same job.

        Returns:
            The created job.
        """
        with self._store.transaction() as session:
            if idempotency_key:
                existing = session.scalar(
                    select(IngestionJob).where(
                        IngestionJob.tenant_id == tenant_id,
                        IngestionJob.idempotency_key == idempotency_key,
                    )
                )
                if existing is not None:
                    return self._to_record(existing)
            job = IngestionJob(
                job_id=f"job_{uuid.uuid4().hex[:20]}",
                tenant_id=tenant_id,
                filename=str(filename)[:255],
                payload_ref=str(payload_ref),
                webhook_url=webhook_url,
                idempotency_key=idempotency_key,
                status="queued",
                progress=0,
            )
            session.add(job)
            session.flush()
            return self._to_record(job)

    def get(self, tenant_id: str, job_id: str) -> JobRecord | None:
        """Return a job scoped to the tenant (IDOR guard).

        Args:
            tenant_id: The caller's tenant.
            job_id: The job id.

        Returns:
            The job, or None when it does not belong to the tenant.
        """
        with self._store.transaction() as session:
            job = session.get(IngestionJob, job_id)
            if job is None or job.tenant_id != tenant_id:
                return None
            return self._to_record(job)

    def list_for_tenant(self, tenant_id: str, limit: int = 50) -> list[JobRecord]:
        """Return the tenant's recent jobs."""
        with self._store.transaction() as session:
            rows = session.scalars(
                select(IngestionJob)
                .where(IngestionJob.tenant_id == tenant_id)
                .order_by(IngestionJob.created_at.desc())
                .limit(limit)
            )
            return [self._to_record(row) for row in rows]

    def claim(self, worker_id: str) -> JobRecord | None:
        """Atomically claim the oldest queued job for ``worker_id``.

        Args:
            worker_id: Stable worker identity (host+pid).

        Returns:
            The claimed job, or None when the queue is empty.
        """
        from sqlalchemy import text

        statement = text(
            """
            UPDATE ingestion_jobs AS job
               SET status = 'running',
                   attempts = job.attempts + 1,
                   locked_at = now(),
                   locked_by = :worker,
                   started_at = COALESCE(job.started_at, now()),
                   stage = 'parsing'
             WHERE job.job_id = (
                   SELECT queued.job_id
                     FROM ingestion_jobs AS queued
                    WHERE queued.status = 'queued'
                    ORDER BY queued.created_at
                    FOR UPDATE SKIP LOCKED
                    LIMIT 1
             )
         RETURNING job.job_id
            """
        )
        import sqlite3

        with self.engine.connect() as connection:
            try:
                if connection.dialect.name == "sqlite":  # pragma: no cover - dev only
                    raise sqlite3.OperationalError("sqlite has no SKIP LOCKED")
                row = connection.execute(statement, {"worker": worker_id}).first()
                connection.commit()
            except Exception:  # noqa: BLE001 - SQLite dev path
                row = self._claim_sqlite(connection)
                connection.commit()
        if row is None:
            return None
        return self.get_any(str(row[0]))

    def get_any(self, job_id: str) -> JobRecord | None:
        """Return a job regardless of tenant (worker-internal use only)."""
        with self._store.transaction() as session:
            job = session.get(IngestionJob, job_id)
            return self._to_record(job) if job is not None else None

    def _claim_sqlite(self, connection: Any) -> Any:
        """Claim a job on SQLite (development/tests; no ``SKIP LOCKED``).

        Args:
            connection: An open SQLAlchemy connection.

        Returns:
            A row containing the claimed job id, or None.
        """
        from sqlalchemy import text

        row = connection.execute(
            text(
                "SELECT job_id FROM ingestion_jobs WHERE status = 'queued' "
                "ORDER BY created_at LIMIT 1"
            )
        ).first()
        if row is None:
            return None
        connection.execute(
            text(
                "UPDATE ingestion_jobs SET status = 'running', "
                "attempts = attempts + 1, started_at = CURRENT_TIMESTAMP, "
                "stage = 'parsing' WHERE job_id = :job_id"
            ),
            {"job_id": row[0]},
        )
        return row

    def progress(self, job_id: str, *, percent: int, stage: str) -> None:
        """Update a running job's progress.

        Args:
            job_id: The job.
            percent: 0-100.
            stage: Human-readable stage name.
        """
        with self._store.transaction() as session:
            session.execute(
                update(IngestionJob)
                .where(IngestionJob.job_id == job_id)
                .values(progress=max(0, min(100, percent)), stage=stage)
            )

    def succeed(self, job_id: str, *, doc_id: str, result: dict[str, Any]) -> None:
        """Mark a job succeeded with its result payload."""
        with self._store.transaction() as session:
            session.execute(
                update(IngestionJob)
                .where(IngestionJob.job_id == job_id)
                .values(
                    status="succeeded",
                    progress=100,
                    stage="done",
                    doc_id=doc_id,
                    result=result,
                    finished_at=_now(),
                )
            )

    def fail(self, job_id: str, error: str) -> str:
        """Record a failure, requeueing while attempts remain.

        Args:
            job_id: The job.
            error: Safe error text (never includes document content).

        Returns:
            The resulting status: ``queued`` (will retry) or ``failed``.
        """
        with self._store.transaction() as session:
            job = session.get(IngestionJob, job_id)
            if job is None:
                return "missing"
            retry = job.attempts < job.max_attempts
            job.status = "queued" if retry else "failed"
            job.error = error[:500]
            job.stage = "retrying" if retry else "failed"
            job.locked_at = None
            job.locked_by = None
            if not retry:
                job.finished_at = _now()
                from backend.app.productization.metrics import get_metrics

                get_metrics().increment("rag_ingestion_jobs_failed_total")
            return job.status

    def cancel(self, tenant_id: str, job_id: str) -> bool:
        """Cancel a queued job (a running job finishes; it is not killed)."""
        with self._store.transaction() as session:
            job = session.get(IngestionJob, job_id)
            if job is None or job.tenant_id != tenant_id:
                return False
            if job.status not in {"queued", "failed"}:
                return False
            job.status = "canceled"
            job.finished_at = _now()
            return True

    @staticmethod
    def _to_record(job: IngestionJob) -> JobRecord:
        """Project a row onto the read model."""
        created = job.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=_dt.UTC)
        finished = job.finished_at
        if finished is not None and finished.tzinfo is None:
            finished = finished.replace(tzinfo=_dt.UTC)
        return JobRecord(
            job_id=job.job_id,
            tenant_id=job.tenant_id,
            status=job.status,
            progress=int(job.progress),
            stage=job.stage,
            doc_id=job.doc_id,
            filename=job.filename,
            error=job.error,
            attempts=int(job.attempts),
            created_at=created,
            finished_at=finished,
            result=dict(job.result) if job.result else None,
            payload_ref=job.payload_ref,
            webhook_url=job.webhook_url,
        )


_queue: JobQueue | None = None


def get_job_queue() -> JobQueue:
    """Return the process-wide job queue."""
    global _queue
    if _queue is None:
        _queue = JobQueue()
    return _queue


def set_job_queue(queue: JobQueue | None) -> None:
    """Override the process-wide job queue (tests).

    Args:
        queue: The queue to install, or None to reset.
    """
    global _queue
    _queue = queue
