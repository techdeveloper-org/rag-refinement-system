"""Tests for the faithfulness-judge answer sampling (ADR-0023).

The judge costs one call per claim, so a capped run judges a sample of answers. The
sample has to be reproducible and independent of case order, and the report has to
carry the fraction - otherwise a sampled number would read as a full measurement.
"""

from __future__ import annotations

import pytest

from benchmark.judge import (
    JUDGE_SAMPLE_ENV,
    in_judge_sample,
    judge_sample_fraction,
    parse_judge_reply,
    should_judge,
)


def test_default_judges_every_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unset means 1.0: judge everything (the pre-existing behaviour)."""
    monkeypatch.delenv(JUDGE_SAMPLE_ENV, raising=False)
    assert judge_sample_fraction() == 1.0
    assert in_judge_sample("case-1", 1.0) is True


def test_fraction_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The env var sets the fraction and junk falls back to 1.0."""
    monkeypatch.setenv(JUDGE_SAMPLE_ENV, "0.3")
    assert judge_sample_fraction() == pytest.approx(0.3)
    monkeypatch.setenv(JUDGE_SAMPLE_ENV, "not-a-number")
    assert judge_sample_fraction() == 1.0
    monkeypatch.setenv(JUDGE_SAMPLE_ENV, "-2")
    assert judge_sample_fraction() == 0.0
    monkeypatch.setenv(JUDGE_SAMPLE_ENV, "7")
    assert judge_sample_fraction() == 1.0


def test_sample_is_reproducible_and_order_independent() -> None:
    """The same case id always gets the same verdict, whatever the case order."""
    ids = [f"case-{index}" for index in range(500)]
    first = {case_id: in_judge_sample(case_id, 0.3) for case_id in ids}
    second = {case_id: in_judge_sample(case_id, 0.3) for case_id in reversed(ids)}
    assert first == second


def test_sample_size_is_close_to_the_requested_fraction() -> None:
    """A 30% sample of 2,000 ids lands near 30% (a sample, not a prefix)."""
    ids = [f"case-{index}" for index in range(2000)]
    chosen = sum(1 for case_id in ids if in_judge_sample(case_id, 0.3))
    assert 0.22 <= chosen / len(ids) <= 0.38
    # A prefix would take the first 30% of ids in order; that is not what happens.
    assert not all(in_judge_sample(f"case-{index}", 0.3) for index in range(50))


def test_zero_fraction_judges_nothing() -> None:
    """0.0 disables judging without pretending a verdict exists."""
    assert in_judge_sample("any-case", 0.0) is False


def test_judge_never_runs_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    """An offline run never produces a judged faithfulness number."""
    monkeypatch.setenv("FAITHFULNESS_JUDGE", "1")
    assert should_judge("offline") is False
    assert should_judge("openai_compat") is True


def test_unparseable_judge_reply_is_not_guessed() -> None:
    """A reply that is not a verdict is recorded as unjudged, never as supported."""
    assert parse_judge_reply("SUPPORTED\nbecause the numbers match") is True
    assert parse_judge_reply("UNSUPPORTED\nnumber differs") is False
    assert parse_judge_reply("I think this is probably fine") is None
    assert parse_judge_reply("") is None
