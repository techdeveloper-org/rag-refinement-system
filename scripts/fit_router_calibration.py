"""Fit the router confidence calibration on DEV outcomes only (failure A1).

Reads a benchmark ``results.json``, keeps the answerable dev cases, and fits a
monotone map from the router's reported top-1 confidence to "the top-1 section was
actually the right one". Writes the better of Platt / isotonic (by dev log-loss) with
its provenance.

Held-out safety is enforced, not assumed: every document in the results file must be a
dev document (``router.calibration.assert_dev_only``) and the split assignment is
recomputed from the manifest here, so pointing this at a held-out run fails loudly
instead of quietly fitting the gate's own test set.

Usage::

    python scripts/fit_router_calibration.py \
        --results docs/saas/evidence/sprint4/02_real_baseline_dev/dev_real/results.json \
        --out docs/saas/evidence/sprint4/05_calibration/router_calibration.json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmark.manifest import CorpusManifest  # noqa: E402
from benchmark.split import assign, documents_in  # noqa: E402
from router.calibration import (  # noqa: E402
    apply_calibration,
    assert_dev_only,
    fit_calibration,
    save_calibration,
)

MODEL_ENV_NOTE = "router model/proving triple is read from the results file's provider block"


def _pairs(outcomes: list[dict[str, Any]]) -> tuple[list[tuple[float, bool]], list[str]]:
    """Build ``(raw confidence, top-1 correct)`` pairs from outcome rows."""
    pairs: list[tuple[float, bool]] = []
    doc_ids: list[str] = []
    for outcome in outcomes:
        if outcome.get("mode", "evidence") != "evidence":
            continue
        if outcome.get("qtype") in {"unanswerable", "negation"}:
            continue
        confidence = float(outcome.get("route_confidence") or 0.0)
        if confidence <= 0.0:
            continue
        pairs.append((confidence, bool(outcome.get("recall_at_3"))))
        doc_ids.append(str(outcome.get("doc_id")))
    return pairs, doc_ids


def _log_loss(params: Any, pairs: list[tuple[float, bool]]) -> float:
    """Mean log-loss of a mapping on the fitted sample (model selection only)."""
    total = 0.0
    for raw, correct in pairs:
        probability = min(1 - 1e-9, max(1e-9, apply_calibration(params, raw)))
        total += -math.log(probability if correct else 1 - probability)
    return total / max(1, len(pairs))


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        Process exit code (0 fitted, 2 refused/insufficient data).
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=ROOT / "e2e/corpus/manifest.json")
    parser.add_argument("--method", default="auto", choices=["auto", "platt", "isotonic"])
    args = parser.parse_args(argv)

    payload = json.loads(args.results.read_text(encoding="utf-8"))
    outcomes = payload.get("outcomes") or []
    pairs, doc_ids = _pairs(outcomes)
    manifest = CorpusManifest.load(args.manifest)
    dev_docs = documents_in(assign([entry.id for entry in manifest.entries]), "dev")
    assert_dev_only(doc_ids, dev_docs)
    if len(pairs) < 60:
        print(
            f"REFUSED: only {len(pairs)} answerable dev cases in the file; a calibration "
            "needs at least 60 to be worth fitting (state the reason in the report).",
            file=sys.stderr,
        )
        return 2

    candidates = []
    for method in ("platt", "isotonic") if args.method == "auto" else (args.method,):
        try:
            params = fit_calibration(
                pairs,
                method=method,
                fitted_on={
                    "split": "dev",
                    "results": str(args.results),
                    "provider": payload.get("providers", {}),
                    "note": MODEL_ENV_NOTE,
                },
                doc_ids=doc_ids,
            )
        except ValueError as exc:
            print(f"{method}: {exc}", file=sys.stderr)
            continue
        candidates.append((_log_loss(params, pairs), method, params))
    if not candidates:
        print("REFUSED: no method could be fitted on this sample.", file=sys.stderr)
        return 2

    best_loss, best_method, best = min(candidates, key=lambda item: item[0])
    save_calibration(best, args.out)
    print(f"fitted {best_method} on {len(pairs)} dev cases ({len(set(doc_ids))} documents)")
    for loss, method, _params in sorted(candidates, key=lambda item: item[0]):
        print(
            f"  {method:9s} dev log-loss {loss:.4f}"
            f"  (chosen: {'yes' if method == best_method else 'no'})"
        )
    print(f"  mean raw confidence {sum(p for p, _ in pairs) / len(pairs):.3f} → "
          f"calibrated {sum(apply_calibration(best, p) for p, _ in pairs) / len(pairs):.3f}")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
