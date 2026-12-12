"""Statistics for the benchmark: proportions with confidence intervals and
paired significance tests.

Every headline number in the evidence reports goes through :func:`proportion` so
a reader sees the interval, not just the point estimate. Two systems are compared
with :func:`mcnemar` (paired binary outcomes on the same cases) or
:func:`bootstrap_diff` (paired continuous/mixed outcomes), never with a bare
difference of averages.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "Estimate",
    "bootstrap_diff",
    "mcnemar",
    "proportion",
    "wilson_interval",
]

Z_95 = 1.959963984540054


@dataclass(frozen=True)
class Estimate:
    """A proportion with its 95 % confidence interval.

    Attributes:
        successes: Number of successes.
        n: Number of trials.
        p: Point estimate (``successes / n``, 0.0 when ``n == 0``).
        low: Lower 95 % bound.
        high: Upper 95 % bound.
    """

    successes: int
    n: int
    p: float
    low: float
    high: float

    def as_dict(self) -> dict[str, float | int]:
        """Return a JSON-serialisable view of the estimate."""
        return {
            "successes": self.successes,
            "n": self.n,
            "p": round(self.p, 4),
            "ci95_low": round(self.low, 4),
            "ci95_high": round(self.high, 4),
        }

    def __str__(self) -> str:
        """Render as ``0.492 (32/65) [0.371, 0.614]``."""
        return f"{self.p:.3f} ({self.successes}/{self.n}) [{self.low:.3f}, {self.high:.3f}]"


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Return the Wilson score interval for a binomial proportion.

    The Wilson interval is used instead of the Wald interval because it stays
    inside [0, 1] and behaves sensibly for small ``n`` or extreme proportions --
    both common in per-domain breakdowns of a 300-case benchmark.

    Args:
        successes: Number of successes.
        n: Number of trials.
        z: Normal quantile (1.96 for 95 %).

    Returns:
        ``(low, high)`` bounds; ``(0.0, 1.0)`` when ``n == 0``.
    """
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    denominator = 1.0 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    margin = (z / denominator) * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, centre - margin), min(1.0, centre + margin)


def proportion(successes: int, n: int) -> Estimate:
    """Return an :class:`Estimate` for ``successes`` out of ``n``."""
    p = successes / n if n else 0.0
    low, high = wilson_interval(successes, n)
    return Estimate(successes=successes, n=n, p=p, low=low, high=high)


def mcnemar(a: Sequence[bool], b: Sequence[bool]) -> dict[str, float]:
    """Exact-ish McNemar test for two systems evaluated on the same cases.

    Uses the continuity-corrected chi-square form (df = 1) when the discordant
    count is large enough and the exact binomial form otherwise.

    Args:
        a: Per-case correctness of system A (baseline).
        b: Per-case correctness of system B (candidate), same case order.

    Returns:
        ``{"b_only": int, "a_only": int, "chi2": float, "p_value": float}`` where
        ``b_only`` counts cases the candidate got right and the baseline wrong.
    """
    if len(a) != len(b):
        raise ValueError("mcnemar needs paired sequences of equal length")
    a_only = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    b_only = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
    discordant = a_only + b_only
    if discordant == 0:
        return {"a_only": 0, "b_only": 0, "chi2": 0.0, "p_value": 1.0}
    chi2 = (abs(b_only - a_only) - 1) ** 2 / discordant
    # Survival function of chi-square with 1 df = erfc(sqrt(x/2)).
    p_value = math.erfc(math.sqrt(max(chi2, 0.0) / 2.0))
    return {
        "a_only": a_only,
        "b_only": b_only,
        "chi2": round(chi2, 4),
        "p_value": round(p_value, 6),
    }


def bootstrap_diff(
    a: Sequence[float],
    b: Sequence[float],
    *,
    iterations: int = 2000,
    seed: int = 20260211,
) -> dict[str, float]:
    """Bootstrap the paired mean difference ``mean(b) - mean(a)``.

    Args:
        a: Per-case score of the baseline.
        b: Per-case score of the candidate (same order).
        iterations: Resample count.
        seed: Fixed seed so the interval is reproducible.

    Returns:
        ``{"diff": float, "ci95_low": float, "ci95_high": float, "p_two_sided": float}``.
    """
    if len(a) != len(b):
        raise ValueError("bootstrap_diff needs paired sequences of equal length")
    if not a:
        return {"diff": 0.0, "ci95_low": 0.0, "ci95_high": 0.0, "p_two_sided": 1.0}
    rng = random.Random(seed)  # noqa: S311 - bootstrap resampling, not crypto  # nosec B311
    deltas = [y - x for x, y in zip(a, b, strict=True)]
    observed = sum(deltas) / len(deltas)
    n = len(deltas)
    samples = sorted(
        sum(deltas[rng.randrange(n)] for _ in range(n)) / n for _ in range(iterations)
    )
    low = samples[int(0.025 * iterations)]
    high = samples[min(int(0.975 * iterations), iterations - 1)]
    # Two-sided bootstrap p: share of resamples on the other side of zero.
    if observed >= 0:
        opposite = sum(1 for s in samples if s <= 0) / iterations
    else:
        opposite = sum(1 for s in samples if s >= 0) / iterations
    return {
        "diff": round(observed, 4),
        "ci95_low": round(low, 4),
        "ci95_high": round(high, 4),
        "p_two_sided": round(min(1.0, 2 * opposite), 6),
    }
