"""Tests for router confidence calibration (failure A1: needless fallback).

A1 — "needless fallback" — is 39% of the Sprint-2 failures: the model names the right
section with a cautious confidence below the 0.5 floor and the router throws it away.
The fix is a monotone map from raw model confidence to "is the top-1 right", fitted on
dev only.

The properties that must hold (and are asserted here):

* the map is monotone, so the ranking can never be reordered - only the cut point moves;
* held-out outcomes can never be used for fitting (the gate would become circular);
* the router applies the map only when one is configured, so shipping behaviour is
  unchanged until a fit is measured.

Deterministic and offline: no model, no network.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from router.calibration import (
    CalibrationParams,
    apply_calibration,
    assert_dev_only,
    fit_calibration,
    load_calibration,
    save_calibration,
)


def _log_loss(params: CalibrationParams | None, pairs: list[tuple[float, bool]]) -> float:
    """Return the mean log-loss of a mapping on held-out pairs."""
    total = 0.0
    for raw, correct in pairs:
        probability = min(1 - 1e-9, max(1e-9, apply_calibration(params, raw)))
        total += -math.log(probability if correct else 1 - probability)
    return total / len(pairs)


def _synthetic_pairs() -> list[tuple[float, bool]]:
    """A sample where the model is systematically under-confident."""
    return (
        [(0.30, True)] * 20
        + [(0.30, False)] * 10
        + [(0.45, True)] * 35
        + [(0.45, False)] * 10
        + [(0.80, True)] * 24
        + [(0.80, False)] * 4
    )


@pytest.mark.parametrize("method", ["platt", "isotonic"])
def test_calibration_is_monotone(method: str) -> None:
    """A monotone map can never reorder the router's ranking."""
    params = fit_calibration(_synthetic_pairs(), method=method)
    values = [index / 100 for index in range(101)]
    mapped = [apply_calibration(params, value) for value in values]
    assert all(earlier <= later + 1e-9 for earlier, later in zip(mapped, mapped[1:], strict=False))
    assert all(0.0 <= value <= 1.0 for value in mapped)


@pytest.mark.parametrize("method", ["platt", "isotonic"])
def test_calibration_lifts_an_under_confident_model(method: str) -> None:
    """A model that is right at 0.30 confidence gets a probability above the floor."""
    params = fit_calibration(_synthetic_pairs(), method=method)
    assert apply_calibration(params, 0.30) > 0.5
    assert apply_calibration(params, 0.80) >= apply_calibration(params, 0.30)


def test_platt_beats_identity_on_held_out_pairs() -> None:
    """The fit generalises: log-loss on unused pairs improves over the raw scores."""
    fit = fit_calibration(_synthetic_pairs(), method="platt")
    held_out = [(0.32, True)] * 25 + [(0.32, False)] * 5 + [(0.78, True)] * 15 + [(0.78, False)] * 7
    assert _log_loss(fit, held_out) < _log_loss(None, held_out)


def test_identity_mapping_when_no_calibration() -> None:
    """Without a fit the router's own confidences are used unchanged."""
    assert apply_calibration(None, 0.42) == 0.42


def test_fit_refuses_an_empty_sample() -> None:
    """An empty sample is an error, not a silently useless identity fit."""
    with pytest.raises(ValueError, match="zero observations"):
        fit_calibration([])


def test_fit_refuses_an_unknown_method() -> None:
    """A typo in the method cannot silently produce an uncalibrated curve."""
    with pytest.raises(ValueError, match="unknown calibration method"):
        fit_calibration(_synthetic_pairs(), method="magic")


def test_held_out_documents_can_never_be_fitted_on() -> None:
    """The guard that keeps the gate honest: no held-out doc id in a fit."""
    assert_dev_only(["doc-a"], ["doc-a", "doc-b"])
    with pytest.raises(ValueError, match="non-dev outcomes"):
        assert_dev_only(["doc-a", "doc-heldout"], ["doc-a"])


def test_round_trip(tmp_path: Path) -> None:
    """A fit survives save/load with its provenance (so a number can be traced)."""
    fit = fit_calibration(
        _synthetic_pairs(),
        method="isotonic",
        fitted_on={"split": "dev", "model": "router-x"},
        doc_ids=["doc-a"],
    )
    path = tmp_path / "calibration.json"
    save_calibration(fit, path)
    loaded = load_calibration(path)
    assert loaded is not None
    assert loaded.method == "isotonic"
    assert loaded.n == fit.n
    assert loaded.fitted_on["model"] == "router-x"
    assert loaded.doc_ids == ["doc-a"]
    for value in (0.1, 0.35, 0.6, 0.95):
        assert loaded.apply(value) == pytest.approx(fit.apply(value))


def test_missing_file_is_no_calibration(tmp_path: Path) -> None:
    """An unset path means identity behaviour, never a crash at import time."""
    assert load_calibration(None) is None
    assert load_calibration("") is None
    assert load_calibration(tmp_path / "absent.json") is None


def test_corrupt_file_is_rejected(tmp_path: Path) -> None:
    """A file with an unknown method is rejected instead of producing garbage."""
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"method": "nope"}), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown calibration method"):
        load_calibration(path)
