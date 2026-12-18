"""Pins the benchmark's pacing/retry wrapper (`benchmark/rate_limit.py`).

The first real-model dev run died on Groq's free-tier rate limit: a 190-section TOC
digest is ~25k tokens and the ceiling is 250k tokens/minute, so the run needs pacing and
a backoff longer than the provider's own ~1 s. These tests use an injected clock, sleep
and jitter, so they are instant and deterministic.
"""

from __future__ import annotations

from typing import Any

import pytest
from benchmark.rate_limit import PacedLLM, RateBudget, is_retryable, paced_from_env

pytestmark = pytest.mark.anyio


def anyio_backend() -> str:
    """Run the async tests on asyncio (the production loop)."""
    return "asyncio"


class _Flaky:
    """Fails ``failures`` times with ``error``, then returns a fixed reply."""

    def __init__(self, failures: int, error: BaseException, reply: str = '{"ok": true}') -> None:
        """Initialize the fake provider."""
        self.failures = failures
        self.error = error
        self.reply = reply
        self.calls = 0

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Fail until the quota is used up, then answer."""
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.reply


class _RateLimitError(Exception):
    """A 429-shaped error, as the provider adapter raises it."""

    status = 429


class _AuthError(Exception):
    """A 401-shaped error: never retryable."""

    status = 401


class _Clock:
    """A monotonic clock the sleep function advances."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Read the clock."""
        return self.now

    async def sleep(self, seconds: float) -> None:
        """Advance the clock."""
        self.now += seconds


@pytest.mark.anyio
async def test_retries_a_rate_limit_then_succeeds() -> None:
    """A transient 429 must not abort the run."""
    clock = _Clock()
    wrapper = PacedLLM(
        _Flaky(2, _RateLimitError("429")),
        max_attempts=5,
        base_delay_s=2.0,
        sleep=clock.sleep,
        clock=clock,
        jitter=lambda: 0.0,
    )
    reply = await wrapper.complete("sys", [{"role": "user", "content": "q"}])
    assert reply == '{"ok": true}'
    assert wrapper.retries == 2


@pytest.mark.anyio
async def test_gives_up_after_max_attempts() -> None:
    """Persistent throttling raises instead of recording a fake answer."""
    clock = _Clock()
    wrapper = PacedLLM(
        _Flaky(99, _RateLimitError("429")),
        max_attempts=3,
        base_delay_s=1.0,
        sleep=clock.sleep,
        clock=clock,
        jitter=lambda: 0.0,
    )
    with pytest.raises(_RateLimitError):
        await wrapper.complete("sys", [{"role": "user", "content": "q"}])
    assert wrapper.calls == 3


@pytest.mark.anyio
async def test_auth_errors_are_not_retried() -> None:
    """A bad key must fail immediately, not burn the retry budget."""
    clock = _Clock()
    wrapper = PacedLLM(
        _Flaky(99, _AuthError("401")),
        max_attempts=5,
        sleep=clock.sleep,
        clock=clock,
    )
    with pytest.raises(_AuthError):
        await wrapper.complete("sys", [{"role": "user", "content": "q"}])
    assert wrapper.calls == 1


@pytest.mark.anyio
async def test_pacing_spaces_calls_by_the_minimum_interval() -> None:
    """Two back-to-back calls are separated by the configured interval."""
    clock = _Clock()
    inner = _Flaky(0, _RateLimitError("never"))
    wrapper = PacedLLM(inner, min_interval_s=7.0, sleep=clock.sleep, clock=clock)
    await wrapper.complete("sys", [{"role": "user", "content": "a"}])
    first = clock.now
    await wrapper.complete("sys", [{"role": "user", "content": "b"}])
    assert clock.now - first >= 7.0


@pytest.mark.anyio
async def test_backoff_grows_exponentially_and_is_capped() -> None:
    """Delay doubles per attempt and never exceeds the cap."""
    delays: list[float] = []
    clock = _Clock()

    async def _sleep(seconds: float) -> None:
        delays.append(seconds)
        await clock.sleep(seconds)

    wrapper = PacedLLM(
        _Flaky(99, _RateLimitError("429")),
        max_attempts=5,
        base_delay_s=2.0,
        max_delay_s=5.0,
        sleep=_sleep,
        clock=clock,
        jitter=lambda: 1.0,
    )
    with pytest.raises(_RateLimitError):
        await wrapper.complete("sys", [{"role": "user", "content": "q"}])
    assert delays == [2.0, 4.0, 5.0, 5.0]


@pytest.mark.anyio
async def test_stream_answer_retries_the_whole_answer() -> None:
    """A generator that fails mid-collection is retried as a whole, then yielded."""

    class _Gen:
        def __init__(self) -> None:
            self.attempts = 0

        async def stream_answer(self, query: str, sections: list[Any]) -> Any:
            self.attempts += 1
            if self.attempts == 1:
                raise _RateLimitError("429")
            for fragment in ("he", "llo"):
                yield fragment

    clock = _Clock()
    wrapper = PacedLLM(_Gen(), max_attempts=3, sleep=clock.sleep, clock=clock, jitter=lambda: 0.0)
    text = "".join([fragment async for fragment in wrapper.stream_answer("q", [])])
    assert text == "hello"
    assert wrapper.retries == 1


def test_retryable_classification() -> None:
    """Only throttling/transient failures are retried."""
    assert is_retryable(_RateLimitError("429")) is True
    assert is_retryable(_AuthError("401")) is False
    assert is_retryable(Exception("rate limit exceeded")) is True


@pytest.mark.anyio
async def test_a_shared_budget_paces_several_roles_together() -> None:
    """Router, generator and judge on one key must share one interval.

    Pacing each wrapper separately let three calls leave in the same second, which is
    what tripped the free tier's requests-per-minute limit during the Gemini pilot.
    """
    clock = _Clock()
    budget = RateBudget(4.0)
    router = PacedLLM(
        _Flaky(0, _RateLimitError("never")), budget=budget, sleep=clock.sleep, clock=clock
    )
    generator = PacedLLM(
        _Flaky(0, _RateLimitError("never")), budget=budget, sleep=clock.sleep, clock=clock
    )
    await router.complete("sys", [{"role": "user", "content": "a"}])
    first = clock.now
    await generator.complete("sys", [{"role": "user", "content": "b"}])
    assert clock.now - first >= 4.0


def test_paced_from_env_reads_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pacing and retry budget come from the environment file."""
    monkeypatch.setenv("BENCHMARK_MIN_INTERVAL_S", "8")
    monkeypatch.setenv("BENCHMARK_MAX_RETRIES", "4")
    wrapper = paced_from_env(_Flaky(0, _RateLimitError("x")))
    assert wrapper.min_interval_s == 8.0
    assert wrapper.max_attempts == 4
