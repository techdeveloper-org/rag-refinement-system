"""Crash-safe case journal: every finished case is on disk before the next one starts.

Why this exists: a real-model dev pass costs quota, and quota is the scarcest thing in
this project. Four Sprint-4 attempts were killed by a free tier's daily request cap
(BLOCKERS B5, B7) and every one of them threw away the cases it had already paid for,
because results only reached disk once the whole run finished. On a capped endpoint a
pass must be able to stop at case 437 and continue at case 438 tomorrow.

The journal is one JSON object per line (JSONL), appended and flushed after each case:

    2026-12-14T09:12:04Z {"case_id": "...", "mode": "evidence", ...}

An interrupted run therefore leaves a readable prefix, and ``--resume`` skips exactly the
``(case_id, mode)`` pairs already present. A line that failed to parse is counted and
skipped rather than crashing the resume: a torn last line is the normal signature of a
killed process.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

__all__ = [
    "JOURNAL_NAME",
    "append_journal",
    "journal_key",
    "load_journal",
    "resume_partitions",
]

JOURNAL_NAME = "cases.jsonl"
"""File name of the journal inside a run's ``--out`` directory."""


def journal_key(case_id: str, mode: str) -> str:
    """Return the journal key for one case in one mode.

    Args:
        case_id: Benchmark case id.
        mode: Routing mode (``router_only`` / ``evidence``).

    Returns:
        A stable string key.
    """
    return f"{mode}::{case_id}"


def append_journal(path: Path, payload: dict[str, Any]) -> None:
    """Append one finished case to the journal and flush it to the OS.

    The flush is the point: a process killed by a 429-induced abort or by the operator
    must not lose the case that just cost a request.

    Args:
        path: Journal path (parent directories are created).
        payload: JSON-serialisable case record.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def load_journal(path: Path) -> tuple[dict[str, dict[str, Any]], int]:
    """Read a journal into ``key -> record``.

    Args:
        path: Journal path.

    Returns:
        ``(records, bad_lines)``. A missing file yields ``({}, 0)``; unparseable lines
        (a torn tail after a kill) are counted and skipped.
    """
    if not path.is_file():
        return {}, 0
    records: dict[str, dict[str, Any]] = {}
    bad = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            bad += 1
            continue
        if not isinstance(payload, dict):
            bad += 1
            continue
        case_id = str(payload.get("case_id") or "")
        mode = str(payload.get("mode") or "")
        if not case_id or not mode:
            bad += 1
            continue
        records[journal_key(case_id, mode)] = payload
    return records, bad


def resume_partitions(
    cases: list[Any],
    mode: str,
    done: dict[str, dict[str, Any]],
) -> tuple[list[Any], list[Any]]:
    """Split cases into the ones already journaled and the ones still to run.

    Args:
        cases: The cases to run, in order.
        mode: Routing mode the journal keys are built for.
        done: ``key -> record`` from :func:`load_journal`.

    Returns:
        ``(finished_cases, pending_cases)``, both in input order.
    """
    finished: list[Any] = []
    pending: list[Any] = []
    for case in cases:
        if journal_key(str(case.case_id), mode) in done:
            finished.append(case)
        else:
            pending.append(case)
    return finished, pending
