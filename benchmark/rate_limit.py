"""Paced/retrying wrappers for hosted providers, used by the benchmark only.

Why this exists: the first real-model dev run (Groq free tier) died on
``RateLimitError`` after the provider's own retry gave up at ~1 s backoff. A 190-section
TOC digest is ~25k input tokens, and the free tier allows 250k tokens per minute, so the
run needs *pacing*, not just retries. The product code is deliberately untouched: this
wrapper sits in the benchmark and changes nothing about what is sent, only when and how
often a failed call is retried.

What it does:

* an async, process-wide minimum interval between calls (``BENCHMARK_MIN_INTERVAL_S``,
  default 0 = no pacing) so token-per-minute ceilings are respected;
* exponential backoff with jitter on retryable failures, capped
  (``BENCHMARK_MAX_RETRIES`` default 6, delay from 2 s doubling to 60 s).

A call that still fails after the retries raises: the run must stop visibly rather than
record a case as answered when it was not.
"""

from __future__ import annotations

import asyncio
import os
import random
import time
from typing import Any

__all__ = [
    "MIN_INTERVAL_ENV",
    "MAX_RETRIES_ENV",
    "PacedLLM",
    "RateBudget",
    "is_retryable",
    "paced_from_env",
]

MIN_INTERVAL_ENV = "BENCHMARK_MIN_INTERVAL_S"
MAX_RETRIES_ENV = "BENCHMARK_MAX_RETRIES"
BASE_DELAY_ENV = "BENCHMARK_RETRY_BASE_S"
MAX_DELAY_ENV = "BENCHMARK_RETRY_MAX_S"


def _env_float(name: str, default: float) -> float:
    """Read a float from the environment, falling back to ``default``.

    Args:
        name: Environment variable name.
        default: Value when unset or unparseable.

    Returns:
        The parsed value.
    """
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def is_retryable(exc: BaseException) -> bool:
    """Return True when a failure is worth retrying (rate limit / transient).

    Args:
        exc: The raised exception.

    Returns:
        True for rate-limit and transient transport failures.
    """
    status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
    if isinstance(status, int) and status in {408, 409, 425, 429, 500, 502, 503, 504}:
        return True
    name = type(exc).__name__
    if name in {"RateLimitError", "APIConnectionError", "APITimeoutError", "TimeoutError"}:
        return True
    message = str(exc).lower()
    return "rate limit" in message or "too many requests" in message


class RateBudget:
    """A request budget shared by several wrappers (per endpoint/key).

    Pacing per wrapper is not enough when the router, the generator and the judge all
    talk to the same free tier: three independent budgets let three calls leave in the
    same second and blow the requests-per-minute ceiling. One budget object is shared by
    every wrapper on that endpoint, so the interval applies to their combined traffic.
    """

    def __init__(self, min_interval_s: float) -> None:
        """Initialize the budget.

        Args:
            min_interval_s: Minimum seconds between any two calls sharing the budget.
        """
        self.min_interval_s = max(0.0, min_interval_s)
        self.interval = self.min_interval_s
        self._next_allowed = 0.0
        self._lock: Any = None

    async def pace(self, clock: Any, sleep: Any) -> None:
        """Wait for this budget's next slot and reserve the one after it.

        Args:
            clock: Monotonic clock.
            sleep: Async sleep function.
        """
        if self.min_interval_s <= 0:
            return
        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:
            now = clock()
            wait = self._next_allowed - now
            if wait > 0:
                await sleep(wait)
                now = clock()
            self._next_allowed = max(now, self._next_allowed) + self.min_interval_s


class PacedLLM:
    """Wrap a router/generator with pacing and retry-with-backoff.

    Implements the same surface the benchmark uses: ``complete(system, messages)`` for a
    router and ``stream_answer(query, sections)`` for a generator.
    """

    def __init__(
        self,
        inner: Any,
        *,
        min_interval_s: float = 0.0,
        max_attempts: int = 6,
        base_delay_s: float = 2.0,
        max_delay_s: float = 60.0,
        sleep: Any = asyncio.sleep,
        clock: Any = time.monotonic,
        jitter: Any = random.random,
        budget: RateBudget | None = None,
    ) -> None:
        """Initialize the wrapper.

        Args:
            inner: The provider object (router or generator).
            min_interval_s: Minimum seconds between two calls (0 disables pacing).
            max_attempts: Total attempts per call before raising.
            base_delay_s: First backoff delay.
            max_delay_s: Backoff ceiling.
            sleep: Async sleep function (injectable for tests).
            clock: Monotonic clock (injectable for tests).
            jitter: 0..1 random source (injectable for tests).
            budget: Shared :class:`RateBudget` (one endpoint, several roles). When
                given, it replaces this wrapper's private pacing slot.
        """
        self.inner = inner
        self.min_interval_s = max(0.0, min_interval_s)
        self.max_attempts = max(1, max_attempts)
        self.base_delay_s = max(0.0, base_delay_s)
        self.max_delay_s = max(self.base_delay_s, max_delay_s)
        self._sleep = sleep
        self._clock = clock
        self._jitter = jitter
        self._next_allowed = 0.0
        self._lock = asyncio.Lock()
        self._budget = budget
        self.calls = 0
        self.retries = 0

    async def _pace(self) -> None:
        """Wait until the next call is allowed, then reserve the following slot."""
        if self._budget is not None:
            await self._budget.pace(self._clock, self._sleep)
            return
        if self.min_interval_s <= 0:
            return
        async with self._lock:
            now = self._clock()
            wait = self._next_allowed - now
            if wait > 0:
                await self._sleep(wait)
                now = self._clock()
            self._next_allowed = max(now, self._next_allowed) + self.min_interval_s

    def _delay(self, attempt: int) -> float:
        """Return the backoff delay for a zero-based attempt."""
        delay = self.base_delay_s * (2**attempt)
        return min(self.max_delay_s, delay) * (0.5 + 0.5 * float(self._jitter()))

    async def _call(self, thunk: Any) -> Any:
        """Run ``thunk`` with pacing and retries.

        Args:
            thunk: Zero-argument async callable performing one provider request.

        Returns:
            The callable's result.

        Raises:
            Exception: The last failure, re-raised after the final attempt.
        """
        last_error: BaseException | None = None
        for attempt in range(self.max_attempts):
            await self._pace()
            self.calls += 1
            try:
                return await thunk()
            except Exception as exc:  # noqa: BLE001 - classified below
                last_error = exc
                if not is_retryable(exc) or attempt == self.max_attempts - 1:
                    raise
                self.retries += 1
                await self._sleep(self._delay(attempt))
        raise last_error  # pragma: no cover - loop always returns or raises

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Call the wrapped router, with pacing and retries."""
        return await self._call(lambda: self.inner.complete(system, messages))

    async def complete_with_usage(self, system: str, messages: list[dict[str, str]]) -> Any:
        """Call the wrapped router's usage-reporting variant, with pacing and retries."""
        return await self._call(lambda: self.inner.complete_with_usage(system, messages))

    async def stream_answer(self, query: str, sections: list[Any]) -> Any:
        """Collect the wrapped generator's answer, with pacing and retries.

        The shipped generator is an async generator; retrying one after it has yielded
        is ambiguous, so the fragments are collected inside the retried call and yielded
        only when the whole answer arrived.

        Args:
            query: The question.
            sections: Routed sections.

        Yields:
            The answer fragments.
        """

        async def _collect() -> list[str]:
            return [fragment async for fragment in self.inner.stream_answer(query, sections)]

        fragments = await self._call(_collect)
        for fragment in fragments:
            yield fragment


def paced_from_env(inner: Any, **overrides: Any) -> PacedLLM:
    """Build a :class:`PacedLLM` configured from the environment.

    Args:
        inner: The provider object to wrap.
        **overrides: Values that win over the environment.

    Returns:
        A configured wrapper.
    """
    options: dict[str, Any] = {
        "min_interval_s": _env_float(MIN_INTERVAL_ENV, 0.0),
        "max_attempts": int(_env_float(MAX_RETRIES_ENV, 6.0)),
        "base_delay_s": _env_float(BASE_DELAY_ENV, 2.0),
        "max_delay_s": _env_float(MAX_DELAY_ENV, 60.0),
    }
    options.update(overrides)
    return PacedLLM(inner, **options)


def shared_budget_from_env() -> RateBudget:
    """Build one budget for every role that talks to the same endpoint.

    Returns:
        A :class:`RateBudget` using ``BENCHMARK_MIN_INTERVAL_S``.
    """
    return RateBudget(_env_float(MIN_INTERVAL_ENV, 0.0))
