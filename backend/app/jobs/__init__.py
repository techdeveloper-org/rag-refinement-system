"""Asynchronous ingestion jobs (ADR-0001).

Postgres is the queue: a job row is claimed with ``SELECT ... FOR UPDATE SKIP
LOCKED``, so several workers cooperate without a second broker, and the row commits
atomically with the quota debit.
"""

from __future__ import annotations

from backend.app.jobs.queue import JobQueue, JobRecord, get_job_queue

__all__ = ["JobQueue", "JobRecord", "get_job_queue"]
