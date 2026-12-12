"""Real-document benchmark harness ("the web-data testing system").

A reproducible, licence-checked corpus of public documents plus an
evidence-generating quality benchmark. Nothing here is tuned: the split is frozen
by document before any measurement, and every report records the provider triple
that produced it so an offline run can never be mistaken for a real-provider run.

Modules:
    manifest: read/validate ``e2e/corpus/manifest.json`` (URL, licence, SHA-256).
    fetch:    polite, resumable, SHA-256-pinned downloader (cache outside git).
    split:    deterministic by-document dev/heldout assignment.
    questions: ground-truth-anchored question synthesis from parsed page text.
    stages:   per-stage diagnostics (TOC, sections, routing, retrieval-in-section).
    metrics:  confidence intervals and paired significance tests.
    runner:   CLI that runs the benchmark and writes the evidence report.

Usage:
    python -m benchmark.runner --split heldout --out docs/saas/evidence/benchmark/2026-02-11
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "1.0.0"
