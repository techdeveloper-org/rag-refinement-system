"""Score router prompt candidates on DEV cases (Step 6 prompt search).

The search is staged, cheapest first:

1. a fixed 20-case dev minibatch scores every candidate (20 calls each);
2. the top 5 go to a larger dev sample;
3. three critique->edit rounds on the best two;
4. a winner is only accepted when it beats the baseline with paired McNemar p < 0.05
   on the larger dev sample - otherwise ``PROMPT_VERSION`` is not bumped.

This script implements stages 1 and 2 (``--stage minibatch|full``). It prints a ranked
table and writes JSON, so the numbers in the report come from a real run. Only dev
documents are read (``assert_dev_only``) and the held-out split is never touched.

Usage::

    python scripts/router_prompt_search.py --stage minibatch --per-candidate 20 \
        --out docs/saas/evidence/sprint4/06_prompt_search/minibatch
    python scripts/router_prompt_search.py --stage full --candidate <id> --candidate <id> \
        --out docs/saas/evidence/sprint4/06_prompt_search/full
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from benchmark.manifest import CorpusManifest, corpus_cache_dir  # noqa: E402
from benchmark.provider_pool import build_role_llm  # noqa: E402
from benchmark.rate_limit import paced_from_env, shared_budget_from_env  # noqa: E402
from benchmark.split import assign, documents_in  # noqa: E402
from benchmark.stages import prepare_document, route_case  # noqa: E402
from router import prompts as prompt_module  # noqa: E402
from router.calibration import assert_dev_only  # noqa: E402
from router.prompts_candidates import BASELINE_ID, candidates  # noqa: E402

SEED = 20260214
"""Fixed minibatch seed: the same 20 cases every candidate, every run."""


async def _load_cases(per_candidate: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load dev questions and build a fixed, stratified minibatch.

    Args:
        per_candidate: Number of cases to score each candidate on.

    Returns:
        ``(cases, stages)`` - case rows with their document TOC and the prepared stages.
    """
    manifest = CorpusManifest.load(ROOT / "e2e" / "corpus" / "manifest.json")
    dev_docs = set(documents_in(assign([entry.id for entry in manifest.entries]), "dev"))
    cache = corpus_cache_dir(ROOT)
    stage_by_doc: dict[str, Any] = {}
    for entry in manifest.entries:
        if entry.id not in dev_docs:
            continue
        path = cache / entry.filename
        if path.is_file():
            stage = prepare_document(entry.id, path)
            if stage.toc:
                stage_by_doc[entry.id] = stage
    question_files = sorted((cache.parent / "benchmark").glob("questions-v2-*-3.json")) + sorted(
        (cache.parent / "benchmark").glob("questions-v2-*-8.json")
    )
    if not question_files:
        raise SystemExit(
            "no cached dev question set; run `python -m benchmark.runner --split dev` once first"
        )
    payload = json.loads(question_files[-1].read_text(encoding="utf-8"))
    rows = [
        row
        for row in payload
        if row["doc_id"] in stage_by_doc and row.get("qtype") not in {"unanswerable", "negation"}
    ]
    rng = random.Random(SEED)  # noqa: S311 - deterministic case selection  # nosec B311
    by_doc: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_doc.setdefault(row["doc_id"], []).append(row)
    picked: list[dict[str, Any]] = []
    docs = sorted(by_doc)
    rng.shuffle(docs)
    while len(picked) < per_candidate and docs:
        for doc_id in list(docs):
            if by_doc[doc_id] and len(picked) < per_candidate:
                picked.append(by_doc[doc_id].pop(0))
        docs = [doc_id for doc_id in docs if by_doc[doc_id]]
    assert_dev_only([row["doc_id"] for row in picked], dev_docs)
    return picked, stage_by_doc


async def _score(
    candidate_id: str,
    system_prompt: str,
    cases: list[dict[str, Any]],
    stage_by_doc: dict[str, Any],
    llm: Any,
) -> dict[str, Any]:
    """Route every case with one candidate prompt and score it.

    Args:
        candidate_id: Candidate id for the row.
        system_prompt: The prompt text to install.
        cases: The minibatch.
        stage_by_doc: Prepared documents.
        llm: The paced routing LLM.

    Returns:
        A result row (recall@1/3, fallback rate, parse failures, latency).
    """
    original = prompt_module.ROUTER_SYSTEM_PROMPT
    prompt_module.ROUTER_SYSTEM_PROMPT = system_prompt
    # build_router_messages reads ROUTER_SYSTEM_PROMPT from its own module globals at
    # call time, so patching the module global is what swaps the prompt (the graph and
    # the hierarchy both call that one function).
    try:
        recall1 = recall3 = fallbacks = parse_failures = 0
        latencies: list[float] = []
        for case in cases:
            stage = stage_by_doc[case["doc_id"]]
            try:
                route = await route_case(stage, case["question"], llm, max_sections=3)
            except Exception:  # noqa: BLE001 - a failed call counts against the candidate
                parse_failures += 1
                continue
            latencies.append(float(route.get("ms") or 0.0))
            ids = [str(section_id) for section_id in route.get("routed_ids") or []]
            if route.get("fallback"):
                fallbacks += 1
            if not ids:
                parse_failures += 1
            expected = set(case["expected_section_ids"])
            recall1 += 1 if expected & set(ids[:1]) else 0
            recall3 += 1 if expected & set(ids[:3]) else 0
        n = max(1, len(cases))
        return {
            "candidate_id": candidate_id,
            "cases": len(cases),
            "recall_at_1": recall1 / n,
            "recall_at_3": recall3 / n,
            "fallback_rate": fallbacks / n,
            "parse_or_call_failures": parse_failures,
            "latency_ms_p50": sorted(latencies)[len(latencies) // 2] if latencies else 0.0,
        }
    finally:
        prompt_module.ROUTER_SYSTEM_PROMPT = original


async def _main(args: argparse.Namespace) -> int:
    """Run the requested stage and write the results."""
    selected = candidates()
    if args.candidate:
        wanted = set(args.candidate)
        selected = [item for item in selected if item.candidate_id in wanted]
        if not selected:
            raise SystemExit(f"no candidate matched {sorted(wanted)}")
    cases, stage_by_doc = await _load_cases(args.per_candidate)
    print(f"scoring {len(selected)} candidate(s) on {len(cases)} dev case(s) …")
    llm = paced_from_env(build_role_llm("router"), budget=shared_budget_from_env())
    rows = []
    for candidate in selected:
        row = await _score(
            candidate.candidate_id, candidate.system_prompt, cases, stage_by_doc, llm
        )
        row["why"] = candidate.why
        rows.append(row)
        print(
            f"  {candidate.candidate_id:24s} recall@3 {row['recall_at_3']:.3f} "
            f"recall@1 {row['recall_at_1']:.3f} fallback {row['fallback_rate']:.3f} "
            f"failures {row['parse_or_call_failures']}"
        )
    rows.sort(key=lambda row: (-row["recall_at_3"], row["fallback_rate"]))
    args.out.mkdir(parents=True, exist_ok=True)
    payload = {
        "stage": args.stage,
        "cases": len(cases),
        "seed": SEED,
        "baseline_id": BASELINE_ID,
        "prompt_version": prompt_module.PROMPT_VERSION,
        "results": rows,
    }
    (args.out / "results.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    lines = [
        f"# Router prompt search — stage `{args.stage}`",
        "",
        f"- cases: {len(cases)} dev cases (seed {SEED})",
        f"- baseline prompt version: {prompt_module.PROMPT_VERSION}",
        "",
        "| rank | candidate | recall@3 | recall@1 | fallback | failures | why |",
        "|---|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(rows, start=1):
        lines.append(
            f"| {index} | {row['candidate_id']} | {row['recall_at_3']:.3f} | "
            f"{row['recall_at_1']:.3f} | {row['fallback_rate']:.3f} | "
            f"{row['parse_or_call_failures']} | {row['why']} |"
        )
    lines.append("")
    (args.out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"\nwrote {args.out}/report.md")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", default="minibatch", choices=["minibatch", "full"])
    parser.add_argument("--per-candidate", type=int, default=20)
    parser.add_argument("--candidate", action="append", default=None)
    parser.add_argument("--out", type=Path, required=True)
    raise SystemExit(asyncio.run(_main(parser.parse_args())))
