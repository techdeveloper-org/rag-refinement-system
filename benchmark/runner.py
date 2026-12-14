"""Benchmark CLI: measure the pipeline on real public documents.

Produces, per run, in ``--out``:

* ``report.md``    — human-readable report with 95 % CIs, gate table, per-domain
                     and per-question-type breakdowns, and the provider triple;
* ``results.json`` — every case outcome (machine readable);
* ``failures.csv`` — one row per failing case, for the failure taxonomy;
* ``stages.json``  — per-document parse/TOC stage table.

The report always records which providers produced the numbers, because an
offline number must never be mistaken for a real-provider number (ADR-0004).

Usage:
    python -m benchmark.runner --split heldout
    python -m benchmark.runner --split dev --limit 10
    python -m benchmark.runner --split all --out docs/saas/evidence/benchmark/x
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import os
import platform
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from benchmark.faithfulness import claim_passages, measure_faithfulness
from benchmark.journal import (
    JOURNAL_NAME,
    append_journal,
    journal_key,
    load_journal,
)
from benchmark.judge import in_judge_sample, judge_claims, judge_sample_fraction, should_judge
from benchmark.manifest import CorpusManifest, corpus_cache_dir
from benchmark.metrics import Estimate, mcnemar, proportion
from benchmark.provider_pool import build_role_llm, role_config, triple_from_env
from benchmark.questions import QuestionCase, build_cases, foreign_entities_for
from benchmark.rate_limit import paced_from_env, shared_budget_from_env
from benchmark.split import assign, documents_in
from benchmark.stages import (
    OFFLINE_PROVIDERS,
    CaseOutcome,
    DocumentStage,
    build_answer_generator,
    fuse_with_evidence,
    generate_answer,
    prepare_document,
    resolve_llm_provider,
    route_case,
    score_answer,
    snippet_in_scope,
    tokens_in,
)

__all__ = ["GATES", "build_router_llm", "run_benchmark"]

GATES: tuple[tuple[str, float, str], ...] = (
    ("toc_success", 0.95, ">="),
    ("recall_at_3", 0.85, ">="),
    ("recall_at_1", 0.65, ">="),
    ("fallback_rate", 0.20, "<="),
    ("answer_correctness", 0.80, ">="),
    ("refusal_rate", 0.85, ">="),
    ("faithfulness", 0.90, ">="),
)
"""Section 6 gates, with their thresholds.

``faithfulness`` is the Sprint-3 addition: the share of an answer's claims that
the cited section text supports. It defaults to *not measured* when a run yields
no claims (every answer refused), never to a pass.
"""


def _sections_with_context(
    stage: DocumentStage, routed: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return the routed sections with their passage text, for faithfulness scoring.

    Args:
        stage: Prepared document.
        routed: Router output entries (``section_id`` + confidence).

    Returns:
        Dicts with ``section_id``, ``title`` and ``context`` in routing order.
    """
    by_id = {str(section["section_id"]): section for section in stage.toc}
    sections: list[dict[str, Any]] = []
    for entry in routed:
        record = by_id.get(str(entry.get("section_id", "")))
        if record is None:
            continue
        sections.append(
            {
                "section_id": str(record["section_id"]),
                "title": str(record["title"]),
                "context": stage.page_range_text(
                    int(record["page_start"]), int(record["page_end"])
                ),
            }
        )
    return sections


def _prompt_version() -> str:
    """Return the router prompt version (recorded in every report)."""
    try:
        from router.prompts import PROMPT_VERSION

        return str(PROMPT_VERSION)
    except Exception:  # noqa: BLE001 - older prompt module has no version
        return "unversioned"


def _answer_generator_name(provider: str | None) -> str:
    """Return the name of the answerer this run used, for the provider triple.

    Named without constructing a hosted generator so a report can be written with
    no credentials; it must match ``benchmark.stages.build_answer_generator``.

    Args:
        provider: ``LLM_PROVIDER`` value or explicit override.

    Returns:
        Human-readable generator name.
    """
    chosen = resolve_llm_provider(provider)
    if chosen in OFFLINE_PROVIDERS:
        return "ExtractiveGenerationLLM (offline, deterministic)"
    return f"backend.app.providers.registry.build_generation({chosen}) (real model)"


def build_router_llm(
    provider: str | None = None,
    confidence_mode: str = "relative",
) -> Any:
    """Build the routing LLM for the benchmark.

    Args:
        provider: ``offline`` (deterministic), ``anthropic`` or ``openai_compat``.
            Defaults to ``$LLM_PROVIDER`` and then ``offline``.
        confidence_mode: Offline-router calibration mode (``relative`` or
            ``absolute``); ignored by hosted providers, which return their own
            confidences.

    Returns:
        An object implementing the ``RouterLLM`` protocol.
    """
    chosen = (provider or os.environ.get("LLM_PROVIDER") or "offline").strip().lower()
    if chosen in {"offline", "deterministic", "local"}:
        from router.local_llm import HeuristicRouterLLM

        return HeuristicRouterLLM(confidence_mode=confidence_mode)
    if chosen in {"openai_compat", "openai-compat", "deepseek", "openai"}:
        from backend.app.providers.openai_compat import OpenAICompatChatLLM

        return OpenAICompatChatLLM.router()
    if chosen == "anthropic":
        from router.llm import ClaudeHaikuRouterLLM

        return ClaudeHaikuRouterLLM()
    raise ValueError(f"unknown LLM provider: {chosen!r}")


DEFAULT_MODES: tuple[str, ...] = ("router_only", "evidence")
"""Routing modes to measure. ``router_only`` is the raw router graph (a diagnostic) and
``evidence`` adds the shipped lexical-evidence fusion.

A real-model run may select ``evidence`` only: it halves the request count, which is
what makes a measurement fit inside a free tier's daily quota. The mode comparison is
then reported as not measured rather than silently dropped.
"""


def parse_modes(raw: str | None) -> tuple[str, ...]:
    """Parse a comma-separated ``--modes`` value.

    Args:
        raw: e.g. ``"evidence"`` or ``"router_only,evidence"``; None keeps the default.

    Returns:
        A tuple of known mode names, de-duplicated, in the given order.

    Raises:
        ValueError: When a requested mode is unknown.
    """
    if not raw:
        return DEFAULT_MODES
    wanted = tuple(part.strip() for part in raw.split(",") if part.strip())
    unknown = [mode for mode in wanted if mode not in DEFAULT_MODES]
    if unknown:
        raise ValueError(f"unknown mode(s): {', '.join(unknown)}")
    ordered: list[str] = []
    for mode in wanted:
        if mode not in ordered:
            ordered.append(mode)
    return tuple(ordered) or DEFAULT_MODES


@dataclass
class RunConfig:
    """Configuration for one benchmark run."""

    split: str = "heldout"
    out: Path = Path("docs/saas/evidence/benchmark/latest")
    llm_provider: str = ""
    embedding_provider: str = ""
    limit: int | None = None
    per_doc: int = 8
    max_sections: int = 3
    modes: tuple[str, ...] = DEFAULT_MODES
    confidence_mode: str = "relative"
    resume: bool = False
    """Continue a run from ``<out>/cases.jsonl`` instead of starting over."""
    max_requests: int | None = None
    """Refuse to start when the pass needs more model requests than this (rule 7)."""


def estimate_requests(
    cases: list[QuestionCase],
    modes: tuple[str, ...],
    done: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Return the minimum model requests a pass will spend (rule 7).

    One routing call and one generation call per case per mode. Hierarchy stages add
    router calls on documents larger than the prompt budget, and the faithfulness judge
    adds one call per judged claim; both are reported separately by
    ``scripts/pass_budget.py``, which measures them from the corpus. The minimum is the
    right number for a hard guard: it must never let a pass start that cannot finish.

    Args:
        cases: The question set for this run.
        modes: Routing modes being measured.
        done: Previously journaled ``key -> record``, skipped by ``--resume``.

    Returns:
        Minimum request count.
    """
    finished = done or {}
    pending = sum(
        1
        for case in cases
        for mode in modes
        if journal_key(case.case_id, mode) not in finished
    )
    return pending * 2


def _resolve_documents(
    manifest: CorpusManifest,
    cache: Path,
) -> tuple[list[tuple[str, Path]], list[str]]:
    """Return ``(available, missing)`` cached document paths."""
    available: list[tuple[str, Path]] = []
    missing: list[str] = []
    for entry in manifest.entries:
        candidate = cache / entry.filename
        if candidate.is_file():
            available.append((entry.id, candidate))
        else:
            missing.append(entry.id)
    return available, missing


def _percentile(values: list[float], fraction: float) -> float:
    """Return a nearest-rank percentile of ``values`` (0.0 when empty)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def _rate(outcomes: list[CaseOutcome], attribute: str) -> Estimate:
    """Return the proportion of ``outcomes`` where ``attribute`` is truthy."""
    return proportion(sum(1 for outcome in outcomes if getattr(outcome, attribute)), len(outcomes))


async def _route_all(
    stages: dict[str, DocumentStage],
    cases: list[QuestionCase],
    domains: dict[str, str],
    llm: Any,
    config: RunConfig,
    mode: str = "router_only",
    judge_llm: Any | None = None,
    generator: Any | None = None,
    judge_fraction: float = 1.0,
    journal_path: Path | None = None,
    done: dict[str, dict[str, Any]] | None = None,
) -> list[CaseOutcome]:
    """Route, retrieve and answer every case, returning measured outcomes.

    Args:
        stages: Prepared documents by id.
        cases: The question set.
        domains: Document id -> domain, used for the breakdown.
        llm: Routing LLM.
        config: Run configuration.
        mode: ``router_only`` (raw router graph) or ``evidence`` (router plus the
            shipped lexical-evidence fusion that ``/v1/route`` applies).
        judge_llm: Faithfulness judge, or None when no real provider is set (an
            offline judge would be a string check with a misleading label).
        generator: Pre-built (already paced) answer generator, shared across cases
            so one pacing budget covers the whole run.
        judge_fraction: Fraction of answers whose claims go to the judge
            (``FAITHFULNESS_JUDGE_SAMPLE``); 1.0 judges every answer.
        journal_path: When set, every finished case is appended here immediately, so a
            run killed by a quota cap keeps the cases it already paid for.
        done: ``journal key -> record`` for cases an earlier attempt finished; those
            are restored from disk instead of being requested again.
    """
    done_records = done or {}
    recovered = 0
    outcomes: list[CaseOutcome] = []
    for index, case in enumerate(cases, start=1):
        previous = done_records.get(journal_key(case.case_id, mode))
        if previous is not None:
            outcomes.append(CaseOutcome.from_dict(previous))
            recovered += 1
            continue
        stage = stages[case.doc_id]
        if not stage.toc:
            continue
        route = await route_case(
            stage,
            case.question,
            llm,
            max_sections=config.max_sections,
        )
        if mode == "evidence":
            fused = fuse_with_evidence(
                stage,
                case.question,
                route,
                max_sections=config.max_sections,
            )
            route["routed_sections"] = fused
            routed_ids = [item["section_id"] for item in fused]
            route["fallback"] = not routed_ids
        else:
            routed_ids = list(route.get("routed_ids", []))
        full_text = "\n".join(stage.pages)
        scope = "\n".join(
            stage.page_range_text(int(section["page_start"]), int(section["page_end"]))
            for section in stage.toc
            if str(section["section_id"]) in set(routed_ids)
        )
        routed_sections = list(route.get("routed_sections", []))
        answer, refused = await generate_answer(
            stage,
            case.question,
            routed_sections,
            provider=config.llm_provider or None,
            generator=generator,
        )
        scored = score_answer(case, answer, refused)
        faith_sections = _sections_with_context(stage, routed_sections)
        faith = measure_faithfulness(answer, faith_sections)
        if judge_llm is not None and faith.claims and in_judge_sample(case.case_id, judge_fraction):
            verdicts = await judge_claims(
                judge_llm,
                [check.claim for check in faith.claims],
                claim_passages(answer, faith_sections),
            )
            if verdicts:
                faith = measure_faithfulness(
                    answer, faith_sections, judge_verdicts=verdicts
                )
        hierarchy = route.get("hierarchy") or {}
        hierarchical = bool(hierarchy.get("used"))
        expected = set(case.expected_section_ids)
        recall1 = bool(expected) and bool(expected & set(routed_ids[:1]))
        recall3 = bool(expected) and bool(expected & set(routed_ids[:3]))
        coverage = (
            len(expected & set(routed_ids)) / len(expected) if expected else 0.0
        )
        outcomes.append(
            CaseOutcome(
                case_id=case.case_id,
                doc_id=case.doc_id,
                qtype=case.qtype,
                mode=mode,
                domain=domains.get(case.doc_id, "unknown"),
                language=case.language,
                question=case.question,
                fallback=bool(route.get("fallback")),
                routed_ids=routed_ids,
                recall_at_1=recall1,
                recall_at_3=recall3,
                coverage=coverage,
                snippet_hit=snippet_in_scope(case, scope),
                correct=bool(scored["correct"]),
                refused=bool(scored["refused"]),
                reason=str(scored["reason"]),
                route_ms=float(route.get("ms", 0.0)),
                scope_tokens=tokens_in(scope),
                full_tokens=tokens_in(full_text),
                answer=answer,
                faith_claims_total=faith.claims_total,
                faith_claims_supported=faith.claims_supported,
                faith_claims_uncited=faith.claims_uncited,
                faith_claims_judged=sum(1 for check in faith.claims if check.judged),
                citation_total=faith.citations_total,
                citation_precise=faith.citations_precise,
                citation_unrouted=faith.citations_unrouted,
                hierarchical=hierarchical,
                hierarchy_stages=int(hierarchy.get("stages") or 0),
                route_confidence=float(
                    (route.get("confidence") or [0.0])[0] if route.get("confidence") else 0.0
                ),
            )
        )
        if journal_path is not None:
            record = outcomes[-1].to_dict()
            # The report truncates stored answers; the journal must not, or a resumed
            # run would publish a truncated answer as if it were the model's output.
            record["answer"] = outcomes[-1].answer
            append_journal(journal_path, record)
        if index % 25 == 0:
            print(f"  … {index}/{len(cases)} cases", flush=True)
    if recovered:
        print(f"  resumed: {recovered}/{len(cases)} case(s) restored from journal", flush=True)
    return outcomes


def _token_reduction(outcomes: list[CaseOutcome]) -> dict[str, float]:
    """Return the token-reduction distribution (scope vs full document)."""
    ratios = [
        outcome.scope_tokens / outcome.full_tokens
        for outcome in outcomes
        if outcome.full_tokens > 0 and outcome.scope_tokens > 0
    ]
    if not ratios:
        return {"median_reduction": 0.0, "p10": 0.0, "p90": 0.0, "n": 0}
    reductions = [1.0 - ratio for ratio in ratios]
    return {
        "median_reduction": statistics.median(reductions),
        "p10": _percentile(reductions, 0.10),
        "p90": _percentile(reductions, 0.90),
        "n": len(reductions),
    }


def _subset(outcomes: list[CaseOutcome], **filters: str) -> list[CaseOutcome]:
    """Return outcomes matching every ``field == value`` filter."""
    selected = outcomes
    for field, value in filters.items():
        selected = [item for item in selected if getattr(item, field) == value]
    return selected


def _summary_block(outcomes: list[CaseOutcome]) -> dict[str, Any]:
    """Build the metric block for a list of outcomes."""
    answerable = [item for item in outcomes if item.answerable]
    refusal_cases = [item for item in outcomes if item.qtype in {"unanswerable", "negation"}]
    route_ms = [item.route_ms for item in outcomes]
    reduction = _token_reduction(outcomes)
    return {
        "cases": len(outcomes),
        "answerable": len(answerable),
        "refusal_cases": len(refusal_cases),
        "recall_at_1": _rate(answerable, "recall_at_1").as_dict(),
        "recall_at_3": _rate(answerable, "recall_at_3").as_dict(),
        "fallback_rate": _rate(outcomes, "fallback").as_dict(),
        "snippet_hit_rate": _rate(answerable, "snippet_hit").as_dict(),
        "answer_correctness": _rate(answerable, "correct").as_dict(),
        "refusal_rate": _rate(refusal_cases, "correct").as_dict(),
        "faithfulness": proportion(
            sum(item.faith_claims_supported for item in outcomes),
            sum(item.faith_claims_total for item in outcomes),
        ).as_dict(),
        "citation_precision": proportion(
            sum(item.citation_precise for item in outcomes),
            sum(item.citation_total for item in outcomes),
        ).as_dict(),
        "faithfulness_detail": {
            "claims": sum(item.faith_claims_total for item in outcomes),
            "uncited_claims": sum(item.faith_claims_uncited for item in outcomes),
            "judged_claims": sum(item.faith_claims_judged for item in outcomes),
            "unrouted_citations": sum(item.citation_unrouted for item in outcomes),
            "answers_with_no_claim": sum(
                1 for item in outcomes if item.faith_claims_total == 0
            ),
        },
        "hierarchical_cases": sum(1 for item in outcomes if item.hierarchical),
        "judged_answers": sum(1 for item in outcomes if item.faith_claims_judged > 0),
        "hierarchy_stage_calls": sum(item.hierarchy_stages for item in outcomes),
        "route_ms_p50": _percentile(route_ms, 0.50),
        "route_ms_p95": _percentile(route_ms, 0.95),
        "token_reduction": reduction,
    }


def _compare_modes(per_mode: dict[str, list[CaseOutcome]]) -> dict[str, Any]:
    """Compare routing modes pairwise with McNemar on paired outcomes.

    Args:
        per_mode: ``mode -> outcomes`` for the same case set.

    Returns:
        ``{"baseline": ..., "candidate": ..., "recall_at_3": {...}, ...}``.
    """
    if len(per_mode) < 2:
        return {}
    modes = list(per_mode)
    baseline, candidate = modes[0], modes[1]
    base_by_case = {item.case_id: item for item in per_mode[baseline]}
    cand_by_case = {item.case_id: item for item in per_mode[candidate]}
    shared = sorted(set(base_by_case) & set(cand_by_case))
    result: dict[str, Any] = {"baseline": baseline, "candidate": candidate, "n": len(shared)}
    for metric in ("recall_at_1", "recall_at_3", "correct"):
        base_values = [bool(getattr(base_by_case[case_id], metric)) for case_id in shared]
        cand_values = [bool(getattr(cand_by_case[case_id], metric)) for case_id in shared]
        result[metric] = {
            "baseline": round(sum(base_values) / max(1, len(shared)), 4),
            "candidate": round(sum(cand_values) / max(1, len(shared)), 4),
            "mcnemar": mcnemar(base_values, cand_values),
        }
    return result


def _fmt(estimate: dict[str, Any]) -> str:
    """Format a proportion dict for the markdown table."""
    return (
        f"{estimate['p']:.3f} ({estimate['successes']}/{estimate['n']}) "
        f"[{estimate['ci95_low']:.3f}, {estimate['ci95_high']:.3f}]"
    )


def _citation_precision_cell(block: dict[str, Any]) -> str:
    """Format citation precision, or say it was not measured.

    Args:
        block: The ``citation_precision`` proportion dict.

    Returns:
        ``_fmt`` output, or ``not measured (no citations)`` for an empty denominator.
    """
    return _fmt(block) if block.get("n") else "not measured (no citations)"


def _gate_rows(summary: dict[str, Any]) -> list[tuple[str, str, str, str]]:
    """Return ``(gate, target, measured, verdict)`` rows for the gate table."""
    measured = {
        "toc_success": summary.get("toc_success_rate", {}),
        "recall_at_3": summary["recall_at_3"],
        "recall_at_1": summary["recall_at_1"],
        "fallback_rate": summary["fallback_rate"],
        "answer_correctness": summary["answer_correctness"],
        "refusal_rate": summary["refusal_rate"],
        "faithfulness": summary.get("faithfulness", {}),
    }
    rows: list[tuple[str, str, str, str]] = []
    for name, threshold, direction in GATES:
        block = measured.get(name) or {}
        if not block or not block.get("n"):
            rows.append((name, f"{direction} {threshold:.2f}", "not measured", "N/A"))
            continue
        value = float(block["p"])
        passed = value >= threshold if direction == ">=" else value <= threshold
        rows.append(
            (
                name,
                f"{direction} {threshold:.2f}",
                _fmt(block),
                "PASS" if passed else "FAIL",
            )
        )
    return rows


def _write_report(
    out: Path,
    config: RunConfig,
    manifest: CorpusManifest,
    stage_table: list[dict[str, Any]],
    summary: dict[str, Any],
    breakdown: dict[str, Any],
    outcomes: list[CaseOutcome],
    missing: list[str],
    elapsed: float,
) -> None:
    """Write ``report.md``, ``results.json``, ``failures.csv`` and ``stages.json``."""
    out.mkdir(parents=True, exist_ok=True)
    resolved_provider = resolve_llm_provider(config.llm_provider or None)
    pool = triple_from_env() if resolved_provider not in OFFLINE_PROVIDERS else None
    provider_triple = {
        "llm_provider": resolved_provider,
        **({"pooled_roles": pool} if pool else {}),
        "embedding_provider": config.embedding_provider or "not_used_in_this_run",
        "answer_generator": _answer_generator_name(config.llm_provider),
        "router_model": os.environ.get("ROUTER_MODEL") or "offline heuristic (no model)",
        "generation_model": os.environ.get("GENERATION_MODEL") or "none (extractive)",
        "router_prompt_version": _prompt_version(),
    }
    lines: list[str] = [
        "# Benchmark report",
        "",
        f"- Generated: {datetime.now(UTC).isoformat(timespec='seconds')}",
        f"- Split: **{config.split}** (frozen by document, see `benchmark/split.py`)",
        f"- Corpus entries in manifest: {len(manifest)}; used in this run: "
        f"{len(stage_table)}; missing from cache: {len(missing)}",
        f"- Wall time: {elapsed:.1f}s",
        f"- Python: {platform.python_version()} on {platform.system()}",
        "",
        "## Provider triple (what produced these numbers)",
        "",
        "```json",
        json.dumps(provider_triple, indent=2),
        "```",
        "",
    ]
    if resolved_provider in OFFLINE_PROVIDERS:
        lines += [
            "> **These are OFFLINE, deterministic-provider numbers.** They are a floor on",
            "> pipeline wiring, not a real-model quality measurement. Rerun with",
            "> `OPENAI_COMPAT_BASE_URL`/`ANTHROPIC_API_KEY` set to measure the real system.",
            "",
        ]
    rows = _gate_rows(summary)
    lines += [
        "## Quality gates (section 6, measured on this split)",
        "",
        "| Gate | Target | Measured (95% CI) | Verdict |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| `{gate}` | {target} | {value} | **{verdict}** |"
        for gate, target, value, verdict in rows
    ]
    lines += [
        "",
        "## Headline metrics",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| cases | {summary['cases']} ({summary['answerable']} answerable, "
        f"{summary['refusal_cases']} refusal-expected) |",
        f"| routing recall@1 | {_fmt(summary['recall_at_1'])} |",
        f"| routing recall@3 | {_fmt(summary['recall_at_3'])} |",
        f"| fallback rate | {_fmt(summary['fallback_rate'])} |",
        f"| evidence in scope | {_fmt(summary['snippet_hit_rate'])} |",
        f"| answer correctness | {_fmt(summary['answer_correctness'])} |",
        f"| unanswerable correctly refused | {_fmt(summary['refusal_rate'])} |",
        f"| faithfulness (claims supported by cited text) | "
        f"{_fmt(summary['faithfulness'])} |",
        f"| citation precision | "
        f"{_citation_precision_cell(summary['citation_precision'])} |",
        f"| claims / uncited / judged | {summary['faithfulness_detail']['claims']} / "
        f"{summary['faithfulness_detail']['uncited_claims']} / "
        f"{summary['faithfulness_detail']['judged_claims']} |",
        f"| answers judged | {summary['judged_answers']} of {summary['cases']} |",
        f"| hierarchical routing | {summary['hierarchical_cases']} cases used the "
        f"two-stage path ({summary['hierarchy_stage_calls']} extra calls) |",
        f"| citations naming a section that was never routed | "
        f"{summary['faithfulness_detail']['unrouted_citations']} |",
        f"| /v1/route p50 | {summary['route_ms_p50']:.1f} ms |",
        f"| /v1/route p95 | {summary['route_ms_p95']:.1f} ms |",
        f"| median token reduction vs full document | "
        f"{summary['token_reduction']['median_reduction'] * 100:.1f}% "
        f"(p10 {summary['token_reduction']['p10'] * 100:.1f}%, "
        f"p90 {summary['token_reduction']['p90'] * 100:.1f}%, "
        f"n={summary['token_reduction']['n']}) |",
        "",
        "## Routing modes (paired comparison)",
        "",
        "`router_only` is the raw router graph; `evidence` adds the production",
        "lexical-evidence fusion that `POST /v1/route` applies",
        "(`_fuse_evidence`), with BM25 standing in for the Qdrant chunk index.",
        "",
        "| Mode | cases | recall@1 | recall@3 | fallback | answer correct |",
        "|---|---|---|---|---|---|",
    ]
    for mode, block in sorted(breakdown.get("by_mode", {}).items()):
        lines.append(
            f"| `{mode}` | {block['cases']} | {_fmt(block['recall_at_1'])} | "
            f"{_fmt(block['recall_at_3'])} | {_fmt(block['fallback_rate'])} | "
            f"{_fmt(block['answer_correctness'])} |"
        )
    comparison = breakdown.get("mode_comparison") or {}
    if comparison:
        lines += [
            "",
            f"Paired McNemar test, n = {comparison['n']} shared cases "
            f"(`{comparison['baseline']}` vs `{comparison['candidate']}`):",
            "",
            "| Metric | baseline | candidate | b_only | a_only | p | significant? |",
            "|---|---|---|---|---|---|",
        ]
        for metric in ("recall_at_1", "recall_at_3", "correct"):
            block = comparison[metric]
            stats = block["mcnemar"]
            lines.append(
                f"| {metric} | {block['baseline']:.3f} | {block['candidate']:.3f} | "
                f"{stats['b_only']} | {stats['a_only']} | {stats['p_value']:.4f} | "
                f"{'yes' if stats['p_value'] < 0.05 else 'no'} |"
            )
    lines += [
        "",
        "## Per domain",
        "",
        "| Domain | cases | recall@1 | recall@3 | fallback | answer correct |",
        "|---|---|---|---|---|---|",
    ]
    for domain, block in sorted(breakdown["by_domain"].items()):
        lines.append(
            f"| {domain} | {block['cases']} | {_fmt(block['recall_at_1'])} | "
            f"{_fmt(block['recall_at_3'])} | {_fmt(block['fallback_rate'])} | "
            f"{_fmt(block['answer_correctness'])} |"
        )
    lines += [
        "",
        "## Per question type",
        "",
        "| Type | cases | recall@3 | answer correct / refused |",
        "|---|---|---|---|",
    ]
    for qtype, block in sorted(breakdown["by_qtype"].items()):
        lines.append(
            f"| {qtype} | {block['cases']} | {_fmt(block['recall_at_3'])} | "
            f"{_fmt(block['answer_correctness'])} |"
        )
    lines += [
        "",
        "## Per document stage (parse → TOC)",
        "",
        "| Document | pages | scenario | sections | parse+TOC ms |",
        "|---|---|---|---|---|",
    ]
    for row in sorted(stage_table, key=lambda item: item["doc_id"]):
        lines.append(
            f"| {row['doc_id']} | {row['page_count']} | {row['scenario']} | "
            f"{row['sections']} | {row['parse_ms']:.0f} |"
        )
    if missing:
        lines += ["", "## Not in cache (download with `make corpus`)", ""]
        lines += [f"- `{doc_id}`" for doc_id in missing]
    lines += [
        "",
        "## Reproduce",
        "",
        "```bash",
        "make corpus      # download + SHA-256 verify (files are never committed)",
        f"python -m benchmark.runner --split {config.split} --out {out.as_posix()}",
        "```",
        "",
    ]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    (out / "results.json").write_text(
        json.dumps(
            {
                "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "split": config.split,
                "providers": provider_triple,
                "summary": summary,
                "breakdown": breakdown,
                "outcomes": [outcome.to_dict() for outcome in outcomes],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    (out / "stages.json").write_text(
        json.dumps(stage_table, indent=2) + "\n", encoding="utf-8"
    )
    with (out / "failures.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "case_id",
                "doc_id",
                "qtype",
                "domain",
                "fallback",
                "recall_at_1",
                "recall_at_3",
                "snippet_hit",
                "correct",
                "refused",
                "reason",
                "question",
                "routed_ids",
            ]
        )
        for outcome in outcomes:
            if outcome.correct and outcome.recall_at_3:
                continue
            writer.writerow(
                [
                    outcome.case_id,
                    outcome.doc_id,
                    outcome.qtype,
                    outcome.domain,
                    outcome.fallback,
                    outcome.recall_at_1,
                    outcome.recall_at_3,
                    outcome.snippet_hit,
                    outcome.correct,
                    outcome.refused,
                    outcome.reason,
                    outcome.question,
                    "|".join(outcome.routed_ids),
                ]
            )


def _questions_fingerprint(
    stages: dict[str, DocumentStage], manifest: CorpusManifest
) -> str:
    """Return the cache key for the question set on this document split.

    The key must cover the TOC as well as the manifest: a TOC change (a new
    extractor version, a coarse entry that now splits at its numbered clauses) gives
    every section a new id, so cached questions would carry ground-truth section ids
    that no longer exist and every recall metric would silently collapse. The TOC is
    hashed by (section_id, page_start, page_end), which is exactly what the ground
    truth is anchored on.

    Args:
        stages: Prepared documents for this split.
        manifest: The corpus manifest the documents came from.

    Returns:
        A short hex digest.
    """
    import hashlib

    toc_shapes = {}
    for doc_id in sorted(stages):
        toc_shapes[doc_id] = [
            [str(section.get("section_id")), int(section.get("page_start") or 0),
             int(section.get("page_end") or 0)]
            for section in stages[doc_id].toc
        ]
    fingerprint = json.dumps(
        {
            "manifest": [
                {"id": entry.id, "sha256": entry.sha256} for entry in manifest.entries
            ],
            "documents": sorted(stages),
            "toc": toc_shapes,
        },
        sort_keys=True,
    )
    return hashlib.sha256(fingerprint.encode()).hexdigest()[:12]


def _load_or_build_cases(
    stages: dict[str, DocumentStage],
    manifest: CorpusManifest,
    cache_dir: Path,
    per_doc: int,
) -> list[QuestionCase]:
    """Build the question set once and cache it on disk (stable across runs)."""
    # The key must cover BOTH the manifest and the documents actually prepared: the
    # cache is filled from ``stages`` (one split), so a manifest-only key let a dev run
    # hand its cached questions to a held-out run, which then filtered them to nothing
    # and reported a zero-case "measurement".
    digest = _questions_fingerprint(stages, manifest)
    cache_file = (
        cache_dir.parent / "benchmark" / f"questions-v2-{digest}-{per_doc}.json"
    )
    if cache_file.is_file():
        raw = json.loads(cache_file.read_text(encoding="utf-8"))
        return [
            QuestionCase(
                case_id=item["case_id"],
                doc_id=item["doc_id"],
                question=item["question"],
                qtype=item["qtype"],
                expected_section_ids=tuple(item["expected_section_ids"]),
                expected_pages=tuple(item["expected_pages"]),
                expected_snippet=item["expected_snippet"],
                expected_keywords=tuple(item["expected_keywords"]),
                language=item.get("language", "en"),
                difficulty=tuple(item.get("difficulty_tags") or ()),
                meta=dict(item.get("meta") or {}),
            )
            for item in raw
        ]
    titles: dict[str, str] = {}
    for entry in manifest.entries:
        prepared = stages.get(entry.id)
        if prepared is not None and prepared.toc:
            titles[entry.id] = str(prepared.toc[0]["title"])
    cases: list[QuestionCase] = []
    for doc_id, stage in stages.items():
        if stage.error or not stage.toc:
            continue
        foreign = foreign_entities_for(doc_id, stage.pages, titles)
        section_texts = {
            str(section["section_id"]): stage.page_range_text(
                int(section["page_start"]), int(section["page_end"])
            )
            for section in stage.toc
        }
        cases.extend(
            build_cases(
                doc_id,
                stage.pages,
                stage.toc,
                section_texts=section_texts,
                language="en",
                difficulty=(),
                foreign_entities=foreign,
                per_doc=per_doc,
            )
        )
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps([case.to_dict() for case in cases], indent=1) + "\n", encoding="utf-8"
    )
    return cases


async def run_benchmark(config: RunConfig) -> dict[str, Any]:
    """Run the benchmark and write the evidence files.

    Args:
        config: Run configuration.

    Returns:
        ``{"summary": ..., "out": str, "gates": [...]}``.
    """
    started = time.perf_counter()
    root = Path.cwd()
    manifest = CorpusManifest.load(root / "e2e" / "corpus" / "manifest.json")
    cache_dir = corpus_cache_dir(root)
    available, missing = _resolve_documents(manifest, cache_dir)
    if not available:
        raise SystemExit(
            "no cached documents: run `make corpus` first (downloads to .cache/corpus)"
        )
    assignment = assign(entry.id for entry in manifest.entries)
    wanted = set(documents_in(assignment, config.split))
    selected = [(doc_id, path) for doc_id, path in available if doc_id in wanted]
    if config.limit:
        selected = selected[: config.limit]

    print(f"preparing {len(selected)} document(s) for split={config.split} …", flush=True)
    stages: dict[str, DocumentStage] = {}
    stage_table: list[dict[str, Any]] = []
    for doc_id, path in selected:
        stage = prepare_document(doc_id, path)
        stages[doc_id] = stage
        stage_table.append(
            {
                "doc_id": doc_id,
                "page_count": stage.page_count,
                "scenario": stage.scenario if not stage.error else "error",
                "sections": len(stage.toc),
                "toc_success": stage.toc_success,
                "parse_ms": round(stage.parse_ms, 1),
                "error": stage.error,
            }
        )
        print(
            f"  {doc_id}: {stage.page_count}p scenario={stage.scenario} "
            f"sections={len(stage.toc)} {'ERROR: ' + stage.error if stage.error else ''}",
            flush=True,
        )

    cases = _load_or_build_cases(stages, manifest, cache_dir, config.per_doc)
    case_by_doc = {doc_id for doc_id, _ in selected}
    cases = [case for case in cases if case.doc_id in case_by_doc]

    # Journal: every finished case reaches disk before the next request, so an
    # interruption (a free tier's daily cap is the usual one) never loses paid work.
    config.out.mkdir(parents=True, exist_ok=True)
    journal_path = config.out / JOURNAL_NAME
    done: dict[str, dict[str, Any]] = {}
    if config.resume:
        done, bad_lines = load_journal(journal_path)
        if not done:
            raise SystemExit(
                f"--resume: {journal_path} holds no finished case; run without "
                "--resume to start a fresh pass"
            )
        print(
            f"resume: {len(done)} finished case(s) in {journal_path.name}"
            + (f" ({bad_lines} unreadable line(s) skipped)" if bad_lines else ""),
            flush=True,
        )
    elif journal_path.exists():
        # Appending a second pass onto the first would silently mix two code versions
        # (and two providers) into one report, so a fresh pass archives the old journal
        # instead of overwriting it: a paid attempt is never destroyed by a rerun.
        archived = journal_path.with_name(
            f"{JOURNAL_NAME}.{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.bak"
        )
        journal_path.replace(archived)
        print(f"fresh pass: earlier journal archived to {archived.name}", flush=True)

    planned = estimate_requests(cases, config.modes, done)
    print(
        f"running {len(cases)} case(s) in mode(s) {','.join(config.modes)} "
        f"— at least {planned} model request(s)",
        flush=True,
    )
    if config.max_requests is not None and planned > config.max_requests:
        raise SystemExit(
            f"refusing to start: {planned} model request(s) needed but --max-requests "
            f"is {config.max_requests}. A pass that cannot finish wastes quota "
            "(rule 7); resume it in a second attempt or raise the cap deliberately."
        )

    resolved_provider = resolve_llm_provider(config.llm_provider or None)
    hosted = resolved_provider not in OFFLINE_PROVIDERS
    if hosted:
        # Each role may point at a different endpoint/key (benchmark/provider_pool.py),
        # so a router that carries a 25k-token TOC digest and a generator with smaller
        # prompts can live on different free tiers. Every hosted call is paced and
        # retried with real backoff: a 190-section digest blows through an 8k
        # tokens/minute free tier (Sprint 3, first real-model attempt).
        # One budget for every hosted role: on a free tier the router, the generator
        # and the judge share the same requests-per-minute ceiling, so pacing them
        # separately (three intervals) is what produced a burst of 429s.
        budget = shared_budget_from_env()
        llm = paced_from_env(build_role_llm("router"), budget=budget)
        generator = paced_from_env(build_role_llm("generation"), budget=budget)
        generator_name = (
            "provider_pool generation "
            f"({role_config('generation').model} @ {role_config('generation').base_url})"
        )
        judge_llm = (
            paced_from_env(build_role_llm("judge"), budget=budget)
            if should_judge(config.llm_provider or None)
            else None
        )
    else:
        llm = build_router_llm(config.llm_provider or None, config.confidence_mode)
        generator, generator_name = build_answer_generator(config.llm_provider or None)
        judge_llm = None
    domains = {entry.id: entry.domain for entry in manifest.entries}
    print(f"  answer generator: {generator_name}", flush=True)
    judge_fraction = judge_sample_fraction()
    if judge_llm is not None:
        print(
            f"  faithfulness judge: ON (real provider, one call per claim; "
            f"{judge_fraction:.0%} of answers sampled)",
            flush=True,
        )

    per_mode: dict[str, list[CaseOutcome]] = {}
    for mode in config.modes:
        print(f"  mode={mode}", flush=True)
        per_mode[mode] = await _route_all(
            stages,
            cases,
            domains,
            llm,
            config,
            mode,
            judge_llm,
            generator,
            judge_fraction,
            journal_path=journal_path,
            done=done,
        )
    primary_mode = "evidence" if "evidence" in per_mode else config.modes[0]
    outcomes = per_mode[primary_mode]

    summary = _summary_block(outcomes)
    summary["judge_sample_fraction"] = judge_fraction
    toc_ok = sum(1 for row in stage_table if row["toc_success"])
    summary["toc_success_rate"] = proportion(toc_ok, len(stage_table)).as_dict()
    by_domain = {
        domain: _summary_block(_subset(outcomes, domain=domain))
        for domain in sorted({outcome.domain for outcome in outcomes})
    }
    by_qtype = {
        qtype: _summary_block(_subset(outcomes, qtype=qtype))
        for qtype in sorted({outcome.qtype for outcome in outcomes})
    }
    mode_summaries = {mode: _summary_block(items) for mode, items in per_mode.items()}
    comparison = _compare_modes(per_mode)
    breakdown = {
        "by_domain": by_domain,
        "by_qtype": by_qtype,
        "by_mode": mode_summaries,
        "mode_comparison": comparison,
    }
    elapsed = time.perf_counter() - started
    _write_report(
        config.out,
        config,
        manifest,
        stage_table,
        summary,
        breakdown,
        outcomes,
        missing,
        elapsed,
    )
    gates = _gate_rows(summary)
    print("\n=== gates ===")
    for gate, target, value, verdict in gates:
        print(f"  {gate:22s} {target:10s} {value:34s} {verdict}")
    print(f"\nreport: {config.out / 'report.md'}")
    return {
        "summary": summary,
        "out": str(config.out),
        "gates": [
            {"gate": gate, "target": target, "measured": value, "verdict": verdict}
            for gate, target, value, verdict in gates
        ],
    }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        Exit code 0 (measurement succeeded) or 1 (a gate failed with --strict).
    """
    parser = argparse.ArgumentParser(description="Run the real-document benchmark.")
    parser.add_argument("--split", default="heldout", choices=["dev", "heldout", "all"])
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--limit", type=int, default=None, help="first N documents")
    parser.add_argument("--per-doc", type=int, default=8)
    parser.add_argument("--provider", default="", help="offline|anthropic|openai_compat")
    parser.add_argument(
        "--modes",
        default=None,
        help=(
            "comma-separated routing modes to measure (default router_only,evidence). "
            "Use 'evidence' for a real-model run: it halves the request count so the "
            "run fits inside a free tier's daily quota."
        ),
    )
    parser.add_argument(
        "--confidence-mode",
        default="relative",
        choices=["relative", "absolute"],
        help="offline router calibration (A/B switch)",
    )
    parser.add_argument("--strict", action="store_true", help="exit 1 when a gate fails")
    parser.add_argument(
        "--resume",
        action="store_true",
        help=(
            "continue the pass in --out from its cases.jsonl, skipping every case that "
            "already finished (an interrupted run keeps its paid work)"
        ),
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=None,
        help=(
            "refuse to start when the pass needs more model requests than this; "
            "see scripts/pass_budget.py for the measured count (rule 7)"
        ),
    )
    args = parser.parse_args(argv)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d")
    out = args.out or Path("docs/saas/evidence/benchmark") / stamp
    try:
        modes = parse_modes(args.modes)
    except ValueError as exc:
        print(f"invalid --modes: {exc}", file=sys.stderr)
        return 2
    config = RunConfig(
        split=args.split,
        out=out,
        modes=modes,
        llm_provider=args.provider,
        embedding_provider=os.environ.get("EMBEDDING_PROVIDER", "offline"),
        limit=args.limit,
        per_doc=args.per_doc,
        confidence_mode=args.confidence_mode,
        resume=args.resume,
        max_requests=args.max_requests,
    )
    result = asyncio.run(run_benchmark(config))
    failed = [gate for gate in result["gates"] if gate["verdict"] == "FAIL"]
    if args.strict and failed:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI
    sys.exit(main())
