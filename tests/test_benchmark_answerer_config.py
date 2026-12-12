"""The benchmark must answer with the SAME answerer configuration as production.

The routing/answer benchmark exists to predict what ``POST /v1/answer`` does. Twice in
this project the harness has drifted from the shipped path and produced numbers that
described a different product (evidence fusion was never wired in - see
``docs/saas/evidence/01_quality/FAILURE_TAXONOMY.md`` F1 - and the answerability
threshold defaulted to 0 instead of the shipped setting). This module pins the second
one: the benchmark's extractive answerer must take ``EXTRACTIVE_MIN_QUERY_COVERAGE``
from ``backend.app.settings.Settings`` unless the environment overrides it, because the
shipped API does.
"""

from __future__ import annotations

import importlib

import benchmark.stages as stages
import pytest


def _reload_settings_default(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """Pin the settings value through the environment and clear the settings cache.

    Args:
        monkeypatch: Pytest monkeypatch fixture.
        value: Value for ``EXTRACTIVE_MIN_QUERY_COVERAGE``.
    """
    from backend.app.settings import get_settings

    monkeypatch.setenv("RAG_SETTINGS_ENV_FILE", "")
    monkeypatch.setenv("EXTRACTIVE_MIN_QUERY_COVERAGE", value)
    get_settings.cache_clear()


def test_answerer_uses_shipped_default_when_env_is_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With no override, the benchmark uses the production threshold (0.45)."""
    from backend.app.settings import get_settings

    _reload_settings_default(monkeypatch, "0.45")
    monkeypatch.delenv("EXTRACTIVE_MIN_QUERY_COVERAGE", raising=False)
    try:
        coverage = stages.answerer_min_query_coverage()
        shipped = get_settings().extractive_min_query_coverage
    finally:
        get_settings.cache_clear()
    assert shipped > 0.0, "the shipped default must gate answers (see DECISIONS/ADR)"
    assert coverage == pytest.approx(shipped)


def test_answerer_honours_an_explicit_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """An explicit env override still wins (dev-split A/B runs need that)."""
    _reload_settings_default(monkeypatch, "0.45")
    monkeypatch.setenv("EXTRACTIVE_MIN_QUERY_COVERAGE", "0.6")
    assert stages.answerer_min_query_coverage() == pytest.approx(0.6)


def test_benchmark_no_longer_defaults_the_gate_off() -> None:
    """A literal 0.0 fallback in the harness source is the bug this pins."""
    source = importlib.import_module("benchmark.stages").__file__
    assert source is not None
    text = open(source, encoding="utf-8").read()  # noqa: SIM115 - read-once check
    assert 'os.environ.get("EXTRACTIVE_MIN_QUERY_COVERAGE", "0")' not in text, (
        "benchmark/stages.py still defaults the answerability gate to 0, so its "
        "refusal numbers describe a configuration production never runs"
    )
