"""Ingestion worker entry point (ADR-0001).

Run as ``python -m backend.worker``. It is a separate process so a slow 1,000-page
PDF never blocks an API replica, and it scales horizontally because job claiming
uses ``FOR UPDATE SKIP LOCKED``.
"""

from __future__ import annotations

from backend.app.jobs.worker import Worker, run_forever, run_once

__all__ = ["Worker", "run_forever", "run_once"]
