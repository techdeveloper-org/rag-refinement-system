"""Classify benchmark failures into the A1-A5 taxonomy and write a ranked report.

The categories are the ones Sprint 1 defined in
``docs/saas/evidence/01_quality/FAILURE_TAXONOMY.md``; this script derives them from a
run's ``results.json`` instead of by hand, so the ranking is reproducible and cannot
drift from the numbers it claims to describe.

* **A1** needless fallback — the router abstained on an answerable question.
* **A2** wrong section — the ground-truth section is not in the router's top 3.
* **A3** evidence outside scope — routed correctly, but the anchor snippet is not inside
  the retrieved scope (retrieval/scope problem, not routing).
* **A4** scoring miss — the snippet is in scope but the answer was not scored correct.
* **A5** unanswerable answered — an unanswerable question was answered instead of refused.

Usage::

    python scripts/failure_taxonomy.py docs/saas/evidence/sprint2/04_offline_same_split \
        --out docs/saas/evidence/sprint2/06_taxonomy
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

CATEGORY_ORDER = ("A2", "A5", "A1", "A3", "A4")

TITLES = {
    "A1": "Needless fallback (abstained on an answerable question)",
    "A2": "Wrong section (ground truth outside the top 3)",
    "A3": "Evidence outside retrieved scope",
    "A4": "Evidence in scope, answer scoring miss",
    "A5": "Unanswerable question answered",
}

FIX_HINT = {
    "A1": "Calibrate router confidence (Platt/isotonic fitted on dev) so fallback fires "
    "when routing is wrong, not when the vocabulary is unusual.",
    "A2": "Section granularity (split coarse chapter-level TOC entries) and/or the router "
    "digest used for scoring; this is a routing problem.",
    "A3": "Retrieval/scope: the routed section is right, the anchor sentence is outside "
    "the retrieved chunk set.",
    "A4": "Answerer scoring: the evidence is in scope but the answer (or its rejection) is wrong.",
    "A5": "Answerability: a lexical coverage threshold cannot separate 'words appear' "
    "from 'fact is present'.",
}


def classify(outcome: dict[str, Any]) -> str | None:
    """Return the taxonomy category for one failed case (``None`` when it passed).

    Args:
        outcome: One entry from ``results.json`` ``outcomes``.

    Returns:
        ``"A1"``..``"A5"`` or ``None``.
    """
    if outcome.get("qtype") == "unanswerable":
        return None if outcome.get("refused") else "A5"
    if outcome.get("fallback"):
        return "A1"
    if not outcome.get("recall_at_3"):
        return "A2"
    if not outcome.get("snippet_hit"):
        return "A3"
    if not outcome.get("correct"):
        return "A4"
    return None


def main(results_path: Path, out: Path, note: str) -> int:
    """Write the taxonomy report.

    Args:
        results_path: Directory containing ``results.json``.
        out: Output directory.
        note: One-line description of the run (split, provider) for the header.

    Returns:
        Process exit code.
    """
    payload = json.loads((results_path / "results.json").read_text(encoding="utf-8"))
    outcomes: list[dict[str, Any]] = payload["outcomes"]
    providers = payload.get("providers", {})

    answerable = [o for o in outcomes if o.get("qtype") != "unanswerable"]
    unanswerable = [o for o in outcomes if o.get("qtype") == "unanswerable"]
    buckets: dict[str, list[dict[str, Any]]] = {key: [] for key in CATEGORY_ORDER}
    passed = 0
    for outcome in outcomes:
        category = classify(outcome)
        if category is None:
            passed += 1
        else:
            buckets[category].append(outcome)

    ranked = sorted(CATEGORY_ORDER, key=lambda key: -len(buckets[key]))
    per_doc: Counter[str] = Counter()
    per_domain: Counter[str] = Counter()
    for outcome in buckets["A2"]:
        per_doc[outcome["doc_id"]] += 1
        per_domain[outcome.get("domain", "?")] += 1

    lines = [
        f"# Failure taxonomy — {note}",
        "",
        f"Source: `{results_path.as_posix()}/results.json` "
        f"({len(outcomes)} cases, {passed} passed, "
        f"{len(outcomes) - passed} failed).",
        "",
        "Regenerate with:",
        "",
        "```bash",
        f"python scripts/failure_taxonomy.py {results_path.as_posix()} --out {out.as_posix()}",
        "```",
        "",
        "## Provider triple",
        "",
        "```json",
        json.dumps(providers, indent=2),
        "```",
        "",
        "## Counts by category (ranked)",
        "",
        "| Rank | # | Category | Count | Share of failures |",
        "|---|---|---|---|---|",
    ]
    total_failed = len(outcomes) - passed
    for rank, key in enumerate(ranked, start=1):
        count = len(buckets[key])
        share = f"{count / total_failed:.1%}" if total_failed else "—"
        lines.append(f"| {rank} | {key} | {TITLES[key]} | {count} | {share} |")

    lines += [
        "",
        f"Answerable cases: {len(answerable)}; unanswerable cases: {len(unanswerable)}.",
        "",
        "## A2 — worst documents",
        "",
        "| Document | A2 count |",
        "|---|---|",
    ]
    for doc, count in per_doc.most_common(10):
        lines.append(f"| `{doc}` | {count} |")
    lines += ["", "## A2 — by domain", "", "| Domain | A2 count |", "|---|---|"]
    for domain, count in per_domain.most_common():
        lines.append(f"| {domain} | {count} |")

    lines += ["", "## Largest category: next fix", ""]
    if ranked:
        top = ranked[0]
        lines.append(
            f"`{top}` ({len(buckets[top])} cases). {FIX_HINT[top]} Sprint 2 works on this "
            "category first; see `docs/saas/evidence/sprint2/07_fixes/`."
        )
    lines += ["", "## Sample cases per category", ""]
    for key in CATEGORY_ORDER:
        cases = buckets[key][:3]
        if not cases:
            continue
        lines.append(f"### {key} — {TITLES[key]}")
        lines.append("")
        for case in cases:
            question = str(case.get("question", ""))[:160]
            lines.append(
                f"- `{case['case_id']}` ({case['doc_id']}, {case.get('qtype')}): "
                f"{question!r} — routed {len(case.get('routed_ids', []))} sections, "
                f"reason `{case.get('reason', '')}`"
            )
        lines.append("")

    out.mkdir(parents=True, exist_ok=True)
    target = out / "FAILURE_TAXONOMY.md"
    target.write_text("\n".join(lines), encoding="utf-8")
    (out / "taxonomy_counts.json").write_text(
        json.dumps(
            {
                "cases": len(outcomes),
                "passed": passed,
                "counts": {key: len(buckets[key]) for key in CATEGORY_ORDER},
                "ranking": ranked,
                "a2_documents": dict(per_doc.most_common()),
                "a2_domains": dict(per_domain.most_common()),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n".join(lines[:24]))
    print(f"\nwrote {target}")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="directory containing results.json")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--note", default="dev split, offline providers")
    args = parser.parse_args()
    raise SystemExit(main(args.results, args.out, args.note))
