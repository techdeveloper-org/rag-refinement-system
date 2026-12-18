"""Confidence calibration for the router (failure A1: needless fallback).

The router thresholds on the confidence the *model* reports. Those numbers are not
probabilities: a model that is right but cautious says 0.45, the threshold drops the
section, and the product falls back to a whole-document search for no reason. A1
("needless fallback") is 39% of the Sprint-2 failures.

Calibration fits a monotone map from raw model confidence to an empirical
"is this top-1 actually right" probability, on **dev only**, and stores the fit with
its provenance. Two properties matter and are tested:

* the map is monotone, so it can never reorder the router's ranking — it only moves
  the cut point, which is exactly what the fallback rate is about;
* fitting refuses to read held-out outcomes (`assert_dev_only`), so the calibration
  cannot quietly leak the split that decides the gate. Held-out results are for
  measuring, never for fitting.

Two methods are supported: Platt scaling (a logistic fit on the logit of the raw
confidence) and isotonic regression (pool-adjacent-violators). Isotonic fits the dev
sample more closely but can produce flat regions; Platt is smoother and better
behaved with few hundred cases, which is what a free tier affords.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

__all__ = [
    "CALIBRATION_FILE_ENV",
    "CalibrationParams",
    "apply_calibration",
    "assert_dev_only",
    "fit_calibration",
    "load_calibration",
    "save_calibration",
]

CALIBRATION_FILE_ENV = "ROUTER_CALIBRATION_FILE"
"""Env var pointing at a fitted calibration JSON; unset means identity mapping."""

_EPS = 1e-6
"""Clamp so a raw 0.0/1.0 confidence cannot produce an infinite logit."""

_METHODS = ("platt", "isotonic")


def _sigmoid(value: float) -> float:
    """Numerically stable logistic function."""
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exp_value = math.exp(value)
    return exp_value / (1.0 + exp_value)


def _logit(value: float) -> float:
    """Log-odds of a confidence, clamped away from 0 and 1."""
    clamped = min(1.0 - _EPS, max(_EPS, value))
    return math.log(clamped / (1.0 - clamped))


@dataclass
class CalibrationParams:
    """A fitted monotone confidence map plus the provenance needed to trust it.

    Attributes:
        method: ``platt`` or ``isotonic``.
        a: Platt slope.
        b: Platt intercept.
        xs: Isotonic breakpoints (raw scores), ascending.
        ys: Isotonic values, ascending (parallel to ``xs``).
        n: Number of (confidence, correct) pairs the fit used.
        fitted_on: Human-readable provenance (split, model, prompt version, time).
        doc_ids: The documents the fit read (a held-out doc id here is a bug).
    """

    method: str = "platt"
    a: float = 1.0
    b: float = 0.0
    xs: list[float] = field(default_factory=list)
    ys: list[float] = field(default_factory=list)
    n: int = 0
    fitted_on: dict[str, Any] = field(default_factory=dict)
    doc_ids: list[str] = field(default_factory=list)

    def apply(self, raw: float) -> float:
        """Map one raw confidence through the fitted curve.

        Args:
            raw: The model's reported confidence in ``[0, 1]``.

        Returns:
            The calibrated confidence in ``[0, 1]``.
        """
        return apply_calibration(self, raw)

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON form."""
        return asdict(self)


def apply_calibration(params: CalibrationParams | None, raw: float) -> float:
    """Apply a calibration, or return the input unchanged when there is none.

    Args:
        params: Fitted parameters, or None for the identity mapping.
        raw: Raw confidence in ``[0, 1]``.

    Returns:
        Calibrated confidence in ``[0, 1]``.
    """
    if params is None:
        return raw
    value = float(raw)
    if params.method == "isotonic":
        if not params.xs:
            return value
        return _interpolate(params.xs, params.ys, value)
    return _sigmoid(params.a * _logit(value) + params.b)


def _interpolate(xs: Sequence[float], ys: Sequence[float], value: float) -> float:
    """Piecewise-linear interpolation of an isotonic curve, clamped at the ends."""
    if value <= xs[0]:
        return ys[0]
    if value >= xs[-1]:
        return ys[-1]
    for index in range(1, len(xs)):
        if value <= xs[index]:
            left, right = xs[index - 1], xs[index]
            if right - left < _EPS:
                return ys[index]
            weight = (value - left) / (right - left)
            return (1.0 - weight) * ys[index - 1] + weight * ys[index]
    return ys[-1]


def _fit_platt(pairs: Sequence[tuple[float, bool]]) -> tuple[float, float]:
    """Fit ``sigmoid(a * logit(raw) + b)`` by gradient descent.

    The loss is log-loss; the gradient is analytic. Deliberately simple, deterministic
    and dependency-free (no scikit-learn in this project) - a few hundred pairs and
    two parameters need nothing more.

    Args:
        pairs: ``(raw confidence, was the top-1 section correct)`` outcomes.

    Returns:
        ``(a, b)``.
    """
    xs = [_logit(raw) for raw, _ in pairs]
    ys = [1.0 if correct else 0.0 for _, correct in pairs]
    a, b = 1.0, 0.0
    rate = 0.05
    n = max(1, len(pairs))
    for _ in range(4000):
        grad_a = 0.0
        grad_b = 0.0
        for x, y in zip(xs, ys, strict=True):
            error = _sigmoid(a * x + b) - y
            grad_a += error * x
            grad_b += error
        a -= rate * grad_a / n
        b -= rate * grad_b / n
        if abs(grad_a / n) < 1e-9 and abs(grad_b / n) < 1e-9:
            break
    return a, b


def _fit_isotonic(pairs: Sequence[tuple[float, bool]]) -> tuple[list[float], list[float]]:
    """Fit a monotone step curve with pool-adjacent-violators.

    Args:
        pairs: ``(raw confidence, correct)`` outcomes.

    Returns:
        ``(xs, ys)`` - the observed raw scores ascending and their pooled means.
    """
    grouped: dict[float, list[float]] = {}
    for raw, correct in pairs:
        grouped.setdefault(round(float(raw), 4), []).append(1.0 if correct else 0.0)
    xs = sorted(grouped)
    means = [sum(grouped[x]) / len(grouped[x]) for x in xs]
    weights = [len(grouped[x]) for x in xs]
    # Pool adjacent violators.
    index = 0
    while index < len(means) - 1:
        if means[index] <= means[index + 1] + 1e-12:
            index += 1
            continue
        total_weight = weights[index] + weights[index + 1]
        pooled = (
            means[index] * weights[index] + means[index + 1] * weights[index + 1]
        ) / total_weight
        means[index : index + 2] = [pooled]
        weights[index : index + 2] = [total_weight]
        xs[index : index + 2] = [xs[index]]
        index = max(0, index - 1)
    return xs, means


def fit_calibration(
    pairs: Iterable[tuple[float, bool]],
    *,
    method: str = "platt",
    fitted_on: dict[str, Any] | None = None,
    doc_ids: Sequence[str] | None = None,
) -> CalibrationParams:
    """Fit a calibration curve from ``(raw confidence, top-1 correct)`` pairs.

    Args:
        pairs: The observations, all from the dev split (see :func:`assert_dev_only`).
        method: ``platt`` or ``isotonic``.
        fitted_on: Provenance recorded with the fit.
        doc_ids: Documents the observations came from.

    Returns:
        The fitted parameters.

    Raises:
        ValueError: On an unknown method or an empty sample.
    """
    if method not in _METHODS:
        raise ValueError(f"unknown calibration method {method!r}; choose from {_METHODS}")
    sample = list(pairs)
    if not sample:
        raise ValueError("cannot fit a calibration on zero observations")
    provenance = dict(fitted_on or {})
    provenance.setdefault("fitted_at", datetime.now(UTC).isoformat(timespec="seconds"))
    if method == "platt":
        a, b = _fit_platt(sample)
        if a <= 0.0:
            raise ValueError(
                "fitted Platt slope is not positive: the dev sample is not consistent "
                "with a monotone confidence map (higher confidence scored worse)"
            )
        return CalibrationParams(
            method="platt",
            a=a,
            b=b,
            n=len(sample),
            fitted_on=provenance,
            doc_ids=sorted(set(doc_ids or [])),
        )
    xs, ys = _fit_isotonic(sample)
    return CalibrationParams(
        method="isotonic",
        xs=xs,
        ys=ys,
        n=len(sample),
        fitted_on=provenance,
        doc_ids=sorted(set(doc_ids or [])),
    )


def assert_dev_only(doc_ids: Iterable[str], dev_doc_ids: Iterable[str]) -> None:
    """Refuse a fit whose documents are not all in the dev split.

    The held-out split is measured once and decides the gate; if a calibration curve
    were fitted on it, the gate verdict would be circular. This is the guard, not a
    convention.

    Args:
        doc_ids: Documents whose outcomes are being fitted.
        dev_doc_ids: The documents the split assigns to dev.

    Raises:
        ValueError: When any document is not a dev document.
    """
    dev = set(dev_doc_ids)
    offenders = sorted({doc for doc in doc_ids if doc not in dev})
    if offenders:
        raise ValueError(
            "refusing to fit a calibration on non-dev outcomes: "
            + ", ".join(offenders[:10])
        )


def save_calibration(params: CalibrationParams, path: Path) -> None:
    """Write a fit to disk (JSON)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(params.as_dict(), indent=2) + "\n", encoding="utf-8")


def load_calibration(path: str | Path | None) -> CalibrationParams | None:
    """Load a fit from disk.

    Args:
        path: JSON path, or None/empty for "no calibration".

    Returns:
        The parameters, or None when no file is configured.

    Raises:
        ValueError: When the file is not a valid fit.
    """
    if not path:
        return None
    resolved = Path(path)
    if not resolved.is_file():
        return None
    payload = json.loads(resolved.read_text(encoding="utf-8"))
    method = str(payload.get("method", "platt"))
    if method not in _METHODS:
        raise ValueError(f"unknown calibration method in {resolved}: {method!r}")
    return CalibrationParams(
        method=method,
        a=float(payload.get("a", 1.0)),
        b=float(payload.get("b", 0.0)),
        xs=[float(x) for x in payload.get("xs", [])],
        ys=[float(y) for y in payload.get("ys", [])],
        n=int(payload.get("n", 0)),
        fitted_on=dict(payload.get("fitted_on") or {}),
        doc_ids=list(payload.get("doc_ids") or []),
    )
