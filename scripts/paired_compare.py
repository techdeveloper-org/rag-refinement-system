"""Paired comparison of two benchmark runs (McNemar + bootstrap on the delta).

Sprint 2 keeps a change only if it improves a metric with statistical support and
does not regress another. This script produces exactly that evidence from two
``results.json`` files: cases are paired by ``case_id``, unmatched cases are dropped
(and reported), and each metric gets an exact McNemar p-value plus a percentile
bootstrap CI on the difference.

Usage::

    python scripts/paired_compare.py \
        --before docs/saas/evidence/sprint2/04_offline_same_split/results.json \
        --after  docs/saas/evidence/sprint2/07_fixes/01_answerability_default/after/results.json \
        --metric refused --metric correct --metric recall_at_3
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any

METRICS = ("correct", "refused", "recall_at_1", "recall_at_3", "snippet_hit", "fallback")

BOOTSTRAP_ROUNDS = 10_000
SEED = 20260212


def mcnemar(a_only: int, b_only: int) -> float:
    """Return the continuity-corrected McNemar p-value (0.0 when no discordance).

    Args:
        a_only: Cases where only the baseline succeeded.
        b_only: Cases where only the candidate succeeded.

    Returns:
        Two-sided p-value.
    """
    import math

    discordant = a_only + b_only
    if discordant == 0:
        return 1.0
    chi2 = (abs(b_only - a_only) - 1) ** 2 / discordant
    return math.erfc(math.sqrt(max(chi2, 0.0) / 2.0))


def bootstrap_delta(
    before: list[int], after: list[int], rounds: int = BOOTSTRAP_ROUNDS, seed: int = SEED
) -> tuple[float, float]:
    """Return a 95 % percentile bootstrap CI for mean(after) - mean(before).

    Args:
        before: Per-case 0/1 values for the baseline.
        after: Per-case 0/1 values for the candidate.
        rounds: Resample count.
        seed: RNG seed (fixed so the CI is reproducible).

    Returns:
        ``(lo, hi)``.
    """
    rng = random.Random(seed)  # noqa: S311  # nosec B311 - statistics, not crypto
    n = len(before)
    if n == 0:
        return (0.0, 0.0)
    deltas = []
    for _ in range(rounds):
        index = [rng.randrange(n) for _ in range(n)]
        delta = sum(after[i] - before[i] for i in index) / n
        deltas.append(delta)
    deltas.sort()
    lo = deltas[int(0.025 * rounds)]
    hi = deltas[int(0.975 * rounds) - 1]
    return (lo, hi)


def _subset(
    outcomes: list[dict[str, Any]],
    only: str | None,
    docs: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Filter outcomes by question type (and optionally by document id).

    The document filter exists so a change that only affects documents above the
    router prompt budget can be measured on the documents *below* it, which proves
    the change did not regress them.
    """
    if docs:
        selected = set(docs)
        outcomes = [o for o in outcomes if o.get("doc_id") in selected]
    if only == "unanswerable":
        return [o for o in outcomes if o.get("qtype") == "unanswerable"]
    if only == "answerable":
        return [o for o in outcomes if o.get("qtype") != "unanswerable"]
    return outcomes


def compare(
    before_path: Path,
    after_path: Path,
    metrics: list[str],
    only: str | None = None,
    docs: list[str] | None = None,
) -> dict[str, Any]:
    """Compare two runs on the requested metrics.

    Args:
        before_path: Baseline ``results.json``.
        after_path: Candidate ``results.json``.
        metrics: Metric names from :data:`METRICS`.
        only: Optional question-type filter.
        docs: Optional document-id filter (``None`` keeps every document).

    Returns:
        A JSON-serialisable summary.
    """
    before = json.loads(before_path.read_text(encoding="utf-8"))
    after = json.loads(after_path.read_text(encoding="utf-8"))

    # Use the primary mode only so the two files describe the same pipeline variant.
    def primary(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
        outcomes = payload["outcomes"]
        modes = {}
        for outcome in outcomes:
            modes.setdefault(outcome.get("mode", "evidence"), 0)
            modes[outcome.get("mode", "evidence")] += 1
        winner = "evidence" if "evidence" in modes else max(modes, key=lambda key: modes[key])
        return {
            str(outcome["case_id"]): outcome
            for outcome in _subset(outcomes, only, docs)
            if outcome.get("mode") == winner
        }

    base = primary(before)
    cand = primary(after)
    shared = sorted(set(base) & set(cand))
    result: dict[str, Any] = {
        "before": str(before_path),
        "after": str(after_path),
        "providers_before": before.get("providers"),
        "providers_after": after.get("providers"),
        "cases_before": len(base),
        "cases_after": len(cand),
        "cases_paired": len(shared),
        "metrics": {},
    }
    for metric in metrics:
        a = [1 if base[case].get(metric) else 0 for case in shared]
        b = [1 if cand[case].get(metric) else 0 for case in shared]
        if not shared:
            continue
        a_only = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
        b_only = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
        mean_before = sum(a) / len(a)
        mean_after = sum(b) / len(b)
        p_value = mcnemar(a_only, b_only)
        lo, hi = bootstrap_delta(a, b)
        result["metrics"][metric] = {
            "before": round(mean_before, 4),
            "after": round(mean_after, 4),
            "delta": round(mean_after - mean_before, 4),
            "delta_ci95": [round(lo, 4), round(hi, 4)],
            "regressions": a_only,
            "improvements": b_only,
            "p_value": float(f"{p_value:.6g}"),
            "significant": p_value < 0.05,
            "n": len(a),
        }
    return result


def to_markdown(summary: dict[str, Any], title: str) -> str:
    """Render a comparison summary as a markdown table.

    Args:
        summary: Output of :func:`compare`.
        title: Heading for the table.

    Returns:
        Markdown text.
    """
    lines = [
        f"## {title}",
        "",
        f"- before: `{summary['before']}`",
        f"- after:  `{summary['after']}`",
        f"- paired cases: {summary['cases_paired']} "
        f"(before {summary['cases_before']}, after {summary['cases_after']})",
        "",
        "| Metric | before | after | delta | delta 95% CI | regressions | improvements "
        "| McNemar p | kept? |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for metric, row in summary["metrics"].items():
        kept = (
            "YES" if row["significant"] and row["delta"] > 0 and row["regressions"] == 0 else "no"
        )
        lines.append(
            f"| `{metric}` | {row['before']:.3f} | {row['after']:.3f} | {row['delta']:+.3f} | "
            f"[{row['delta_ci95'][0]:+.3f}, {row['delta_ci95'][1]:+.3f}] | {row['regressions']} | "
            f"{row['improvements']} | {row['p_value']:.2e} | {kept} |"
        )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--metric", action="append", choices=METRICS)
    parser.add_argument("--only", choices=("answerable", "unanswerable"), default=None)
    parser.add_argument(
        "--doc",
        action="append",
        default=None,
        help="only compare cases from this document id (repeatable)",
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--title", default="Paired comparison")
    args = parser.parse_args()
    summary = compare(
        args.before, args.after, args.metric or list(METRICS), args.only, args.doc
    )
    markdown = to_markdown(summary, args.title)
    print(markdown)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(markdown, encoding="utf-8")
        args.out.with_suffix(".json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
