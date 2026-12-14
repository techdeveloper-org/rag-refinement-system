"""Decide whether a benchmark pass can finish before it spends a single request.

Rule 7 of this project: never start a pass that cannot finish, because a partial pass
burns the quota that was the whole point of measuring and proves nothing (four Sprint-4
attempts died this way - BLOCKERS B5, B7). So the numbers are computed here, from
artifacts already measured on disk, and compared with the endpoint's documented cap:

* router prompt tokens per document - measured by ``scripts/router_prompt_sizes.py``
  (the same prompt builder the router sends, plus the hierarchy stage count);
* the case set and the routed scope size - measured by an earlier run's ``results.json``
  (``scope_tokens`` per case, ``doc_id`` per case);
* claims per answer - sentence split of that run's answers, the same split the
  faithfulness metric uses (a lower bound: stored answers are truncated to 400 chars).

No model is called, so this script is free and can run before a key exists.

Usage::

    python scripts/pass_budget.py --split dev \
        --cases docs/saas/evidence/sprint4/04a_toc_split/dev_offline_split_off/results.json \
        --sizes docs/saas/evidence/sprint5/00_preflight/router_prompt_sizes.txt \
        --judge-sample 0.30 --daily-cap 500
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmark.faithfulness import split_claims  # noqa: E402


def parse_sizes(path: Path) -> dict[str, dict[str, int]]:
    """Read ``router_prompt_sizes.txt`` into per-document prompt sizes.

    Args:
        path: Table written by ``scripts/router_prompt_sizes.py``.

    Returns:
        ``doc_id -> {"whole": int, "largest": int, "stages": int}``.
    """
    sizes: dict[str, dict[str, int]] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(("split:", "documents", "doc ")):
            continue
        parts = line.split()
        if len(parts) != 5:
            continue
        try:
            sizes[parts[0]] = {
                "sections": int(parts[1].replace(",", "")),
                "whole": int(parts[2].replace(",", "")),
                "largest": int(parts[3].replace(",", "")),
                "stages": int(parts[4]),
            }
        except ValueError:
            continue
    return sizes


def load_cases(path: Path) -> list[dict[str, Any]]:
    """Read the case rows of an earlier ``results.json``.

    Args:
        path: A runner results file.

    Returns:
        The outcome dicts it contains.
    """
    payload = json.loads(path.read_text(encoding="utf-8"))
    outcomes = payload.get("outcomes")
    if not isinstance(outcomes, list) or not outcomes:
        raise SystemExit(f"{path} has no outcomes to size a pass from")
    return outcomes


def project(
    outcomes: list[dict[str, Any]],
    sizes: dict[str, dict[str, int]],
    judge_sample: float,
) -> dict[str, Any]:
    """Project requests and input tokens for one pass over these cases.

    Args:
        outcomes: Case rows from an earlier run (one per case, one mode).
        sizes: Per-document router prompt sizes.
        judge_sample: Fraction of answers whose claims go to the judge.

    Returns:
        A dict of projected counts plus the per-document detail they were built from.
    """
    cases = len(outcomes)
    answerable = sum(1 for row in outcomes if row.get("qtype") not in {"unanswerable", "negation"})
    router_requests = 0
    router_tokens = 0
    hierarchy_docs = 0
    missing_sizes = 0
    for row in outcomes:
        size = sizes.get(str(row.get("doc_id")))
        calls = 1
        if size is not None:
            calls = max(1, int(size["stages"]))
            if size["stages"] > 0:
                hierarchy_docs += 1
            router_tokens += int(size["largest"]) * calls
        else:
            missing_sizes += 1
        router_requests += calls
    scope_tokens = [int(row.get("scope_tokens") or 0) for row in outcomes]
    scope_tokens = [value for value in scope_tokens if value > 0]
    avg_scope = sum(scope_tokens) / len(scope_tokens) if scope_tokens else 0
    answers = [str(row.get("answer") or "") for row in outcomes]
    claims = [len(split_claims(answer)) for answer in answers]
    judged_answers = round(cases * judge_sample)
    claims_per_answer = sum(claims) / len(claims) if claims else 0.0
    return {
        "cases": cases,
        "answerable": answerable,
        "unanswerable": cases - answerable,
        "router_requests": router_requests,
        "generation_requests": cases,
        "judge_requests": round(judged_answers * claims_per_answer),
        "judged_answers": judged_answers,
        "claims_per_answer": round(claims_per_answer, 2),
        "router_input_tokens": router_tokens,
        "generation_input_tokens": round(cases * avg_scope),
        "avg_scope_tokens": round(avg_scope),
        "hierarchy_cases": hierarchy_docs,
        "missing_sizes": missing_sizes,
    }


def verdicts(projection: dict[str, Any], daily_cap: int | None) -> list[tuple[str, int, str]]:
    """Compare each role's request count with the endpoint's daily cap.

    Args:
        projection: Output of :func:`project`.
        daily_cap: Requests per day per model, or None when unlimited/unknown.

    Returns:
        ``(role, requests, verdict)`` rows.
    """
    rows: list[tuple[str, int, str]] = []
    for role in ("router", "generation", "judge"):
        requests = int(projection[f"{role}_requests"])
        if daily_cap is None:
            rows.append((role, requests, "no cap supplied"))
        elif requests <= daily_cap:
            rows.append((role, requests, f"fits ({daily_cap}/day, one model)"))
        else:
            rows.append((role, requests, f"CANNOT FINISH ({requests} > {daily_cap}/day)"))
    return rows


def render(projection: dict[str, Any], rows: list[tuple[str, int, str]], split: str) -> list[str]:
    """Format the preflight table.

    Args:
        projection: Output of :func:`project`.
        rows: Output of :func:`verdicts`.
        split: Split name.

    Returns:
        Table lines.
    """
    lines = [
        f"pass budget — split={split}",
        "",
        f"  documents / cases           {projection['cases']} cases "
        f"({projection['answerable']} answerable, {projection['unanswerable']} unanswerable)",
        f"  hierarchy stages used by     {projection['hierarchy_cases']} case(s)",
        f"  router requests (minimum)    {projection['router_requests']:,}",
        f"  generation requests          {projection['generation_requests']:,}",
        f"  judge requests (sampled)     {projection['judge_requests']:,} "
        f"({projection['judged_answers']} answers x {projection['claims_per_answer']} claims)",
        f"  router input tokens          {projection['router_input_tokens']:,}",
        f"  generation input tokens      {projection['generation_input_tokens']:,} "
        f"(avg scope {projection['avg_scope_tokens']:,} tokens/case)",
        "",
        "  role          requests   vs the endpoint's limit",
    ]
    for role, requests, verdict in rows:
        lines.append(f"  {role:12s} {requests:9,}   {verdict}")
    if projection["missing_sizes"]:
        lines.append(
            f"  note: {projection['missing_sizes']} case(s) had no measured prompt size "
            "(counted as a single router call)"
        )
    can_finish = all("CANNOT FINISH" not in verdict for _, _, verdict in rows)
    lines += ["", f"  verdict: {'A PASS CAN FINISH' if can_finish else 'CANNOT FINISH'}"]
    return lines


def main(argv: list[str] | None = None) -> int:
    """Print the preflight table (no model call).

    Args:
        argv: Argument vector.

    Returns:
        0 when a pass fits, 3 when it cannot finish, 2 on bad input.
    """
    parser = argparse.ArgumentParser(description="Size a pass before spending quota.")
    parser.add_argument("--split", default="dev")
    parser.add_argument("--cases", type=Path, required=True, help="earlier results.json")
    parser.add_argument("--sizes", type=Path, required=True, help="router_prompt_sizes.txt")
    parser.add_argument("--judge-sample", type=float, default=0.30)
    parser.add_argument("--daily-cap", type=int, default=None, help="requests/day/model")
    parser.add_argument("--out", type=Path, default=None, help="also write the table here")
    args = parser.parse_args(argv)

    outcomes = load_cases(args.cases)
    sizes = parse_sizes(args.sizes)
    projection = project(outcomes, sizes, args.judge_sample)
    rows = verdicts(projection, args.daily_cap)
    lines = render(projection, rows, args.split)
    text = "\n".join(lines) + "\n"
    print(text)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    return 0 if all("CANNOT FINISH" not in verdict for _, _, verdict in rows) else 3


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
