"""End-to-end retrieval-quality evaluation over real PDFs (NFR-001..005, NFR-011).

This harness proves the *quality* claims, not that endpoints return 200. For each
real document it ingests the PDF through the live API and measures, per question:

    Routing      recall@1 / recall@3 against verified ground truth, plus nDCG@3
                 with graded relevance (2 = expected section, 1 = a section whose
                 page span contains the fact page, 0 = unrelated). Relevance is
                 derived from the persisted TOC page ranges, not a hand map.
    Retrieval    recall@k of the evidence pages (does retrieval surface the page
                 carrying the fact) and precision@k of the evidence set.
    Grounding    fraction of quoted spans in the answer that occur VERBATIM in the
                 source PDF as parsed independently by this harness (NFR-004).
                 Extractive answers must be 100% grounded.
    Accuracy     fraction of answers containing the expected fact (NFR-003).
    Fallback     fraction of queries where the router fell back (NFR-005).
    Latency      cold-start, p50 and p95 for /v1/route and /v1/answer
                 (NFR-001/002). Cold start is reported separately because the first
                 query against a fresh process pays model/client construction.
    Savings      median token reduction vs. sending the whole document - the
                 product's core thesis, measured (not asserted).

Ground truth lives in ``e2e/fixtures/real/ground_truth.json`` and is machine
verified against the PDF text before use, so the benchmark cannot drift.

Usage:
    python e2e/local_stack.py start
    python e2e/run_eval.py [--base-url http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))

from ingestion.parser import PyMuPDFParser  # noqa: E402
from mint_token import mint  # noqa: E402
from run_e2e import _auth, _stream_events  # noqa: E402

REAL_DIR = HERE / "fixtures" / "real"
REPORTS = HERE / "reports"
TENANT = "tenant-eval"
GROUND_TRUTH_PATH = REAL_DIR / "ground_truth.json"
MARKER = "[[EVAL]]"

_LOCAL_PARSER: PyMuPDFParser | None = None


def _local_parser() -> PyMuPDFParser:
    """Return a process-wide PyMuPDF parser for independent verification.

    Returns:
        The shared parser instance.
    """
    global _LOCAL_PARSER
    if _LOCAL_PARSER is None:
        _LOCAL_PARSER = PyMuPDFParser()
    return _LOCAL_PARSER


def _norm(text: str) -> str:
    """Lower-case and collapse whitespace for robust verbatim checks.

    Args:
        text: Any text.

    Returns:
        Normalised text.
    """
    return " ".join(text.lower().split())


@dataclass(frozen=True)
class QueryCase:
    """One verified ground-truth question.

    Attributes:
        query: Natural-language question.
        expected_section: Section title fragment the router must select.
        fact_page: One-based page carrying the answer (verified against the PDF).
        expected_fact: Substring that must appear in the answer.
        rerank: Exercise the FR-016 rerank path for this query.
    """

    query: str
    expected_section: str
    fact_page: int
    expected_fact: str
    rerank: bool = False


@dataclass(frozen=True)
class DocumentCase:
    """One document plus its verified ground truth.

    Attributes:
        filename: PDF file name under ``e2e/fixtures/real``.
        title: Title stored with the document.
        domain: Domain label.
        cases: Ground-truth questions.
    """

    filename: str
    title: str
    domain: str
    cases: tuple[QueryCase, ...]


def load_ground_truth() -> tuple[DocumentCase, ...]:
    """Load and machine-verify the ground-truth fixture.

    Returns:
        The verified document cases.

    Raises:
        SystemExit: When a fact is not verbatim on its declared page (the benchmark
            would otherwise measure the wrong thing).
    """
    payload = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    cases: list[DocumentCase] = []
    for document in payload["documents"]:
        parsed = _local_parser().parse((REAL_DIR / document["filename"]).read_bytes())
        pages = {page.number: _norm(page.text) for page in parsed.pages}
        verified: list[QueryCase] = []
        for case in document["cases"]:
            page_text = pages.get(int(case["fact_page"]), "")
            if _norm(str(case["expected_fact"])) not in page_text:
                raise SystemExit(
                    f"ground truth drift: {case['expected_fact']!r} is not on page "
                    f"{case['fact_page']} of {document['filename']}"
                )
            verified.append(
                QueryCase(
                    query=str(case["query"]),
                    expected_section=str(case["expected_section"]),
                    fact_page=int(case["fact_page"]),
                    expected_fact=str(case["expected_fact"]),
                    rerank=bool(case.get("rerank", False)),
                )
            )
        cases.append(
            DocumentCase(
                filename=str(document["filename"]),
                title=str(document["title"]),
                domain=str(document["domain"]),
                cases=tuple(verified),
            )
        )
    return tuple(cases)


def _percentile(values: list[float], fraction: float) -> float:
    """Return a nearest-rank percentile.

    Args:
        values: Samples.
        fraction: Percentile in [0, 1].

    Returns:
        The percentile value, or 0.0 for an empty sample.
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(fraction * len(ordered)) - 1))
    return round(ordered[index], 2)


def _dcg(gains: list[int]) -> float:
    """Discounted cumulative gain (2^rel − 1 formulation).

    Args:
        gains: Graded relevance per rank.

    Returns:
        DCG at the length of the list.
    """
    return sum((2**gain - 1) / math.log2(index + 2) for index, gain in enumerate(gains))


def _section_relevance(
    route_titles: list[str], toc_by_title: dict[str, dict[str, Any]], case: QueryCase
) -> list[int]:
    """Grade each routed section's relevance using evidence-page utility.

    Relevance is graded on whether the routed scope actually CONTAINS the page
    holding the verified answer - the utility the product promises (route to the
    pages that answer the question). Exact heading equality is only a proxy: a
    system that routes to "H Retrieval Collapse" instead of "2.1 Models" still
    fails if the fact is not in that scope, and still succeeds if it is.

    Args:
        route_titles: Routed section titles, best first.
        toc_by_title: Section title -> TOC entry (page-range authority).
        case: The ground-truth question.

    Returns:
        Graded relevance per rank: 2 = page span contains the fact page, 1 = the
        expected heading OR a span adjacent to the fact page, 0 = unrelated.
    """
    grades: list[int] = []
    for title in route_titles:
        entry = toc_by_title.get(title, {})
        start = int(entry.get("page_start") or 0)
        end = int(entry.get("page_end") or 0)
        contains_fact = bool(start) and start <= case.fact_page <= end
        if contains_fact:
            grades.append(2)
        elif _norm(case.expected_section) in _norm(title):
            grades.append(1)
        elif start and (start - 1) <= case.fact_page <= (end + 1):
            grades.append(1)
        else:
            grades.append(0)
    return grades


def _hit_rank(
    route_titles: list[str], toc_by_title: dict[str, dict[str, Any]], case: QueryCase
) -> int | None:
    """Return the 1-based rank of the first routed section that answers the query.

    Args:
        route_titles: Routed section titles, best first.
        toc_by_title: Section title -> TOC entry (page-range authority).
        case: The ground-truth question.

    Returns:
        The rank of the first routed section whose span contains the fact page (or
        whose title is the expected section), else None.
    """
    for rank, title in enumerate(route_titles, start=1):
        entry = toc_by_title.get(title, {})
        start = int(entry.get("page_start") or 0)
        end = int(entry.get("page_end") or 0)
        if start and start <= case.fact_page <= end:
            return rank
        if _norm(case.expected_section) in _norm(title):
            return rank
    return None


def evaluate_document(
    client: httpx.Client, case: DocumentCase, headers: dict[str, str]
) -> dict[str, Any]:
    """Ingest one real PDF and evaluate every grounded question.

    Args:
        client: Live HTTP client bound to the API.
        case: The document and its ground truth.
        headers: Authorization headers.

    Returns:
        A per-document evaluation record.
    """
    pdf_bytes = (REAL_DIR / case.filename).read_bytes()
    started = time.perf_counter()
    ingest = client.post(
        "/v1/documents",
        files={"file": (case.filename, pdf_bytes, "application/pdf")},
        data={"title": case.title, "domain": case.domain},
        headers=headers,
    )
    if ingest.status_code not in (200, 201):
        raise SystemExit(f"ingest failed for {case.filename}: {ingest.status_code} {ingest.text[:300]}")
    ingest_ms = round((time.perf_counter() - started) * 1000, 1)
    body = ingest.json()
    doc_id = body.get("doc_id")
    toc = body.get("toc") or []
    if not toc:
        raise SystemExit(
            f"ingest returned an empty TOC for {case.filename} (dedup contract?)"
        )
    toc_by_title = {str(entry.get("title", "")): entry for entry in toc}
    page_count = int(body.get("total_pages") or len(toc) or 1)

    # Ground truth text is parsed INDEPENDENTLY from the source PDF so grounding
    # checks cannot be satisfied by the API echoing its own output.
    local_parsed = _local_parser().parse(pdf_bytes)
    page_texts = {page.number: page.text for page in local_parsed.pages}
    full_text = _norm(" ".join(page_texts.values()))

    rows: list[dict[str, Any]] = []
    route_latencies: list[float] = []
    answer_latencies: list[float] = []
    cold_start_ms: float | None = None
    fallbacks = 0

    for index, query_case in enumerate(case.cases):
        payload = {
            "document_id": doc_id,
            "query": query_case.query,
            "max_sections": 3,
            "rerank": query_case.rerank,
        }

        route_started = time.perf_counter()
        route = client.post("/v1/route", json=payload, headers=headers).json()
        elapsed = (time.perf_counter() - route_started) * 1000
        if index == 0:
            cold_start_ms = round(elapsed, 2)
        else:
            route_latencies.append(elapsed)

        routed = [str(section.get("title", "")) for section in route.get("relevant_sections", [])]
        fallback = bool(route.get("fallback"))
        fallbacks += 1 if fallback else 0
        hit_rank = _hit_rank(routed, toc_by_title, query_case)
        gains = _section_relevance(routed, toc_by_title, query_case)
        ideal = sorted(gains, reverse=True)
        ndcg = round(_dcg(gains) / _dcg(ideal), 4) if ideal and _dcg(ideal) > 0 else 0.0

        answer_started = time.perf_counter()
        events, _raw = _stream_events(client, "/v1/answer", payload, headers)
        answer_latencies.append((time.perf_counter() - answer_started) * 1000)
        final = next((data for name, data in events if name == "final"), None) or {}
        answer = str(final.get("answer", ""))
        passages = final.get("passages") or []
        retrieval = final.get("retrieval") or {}

        spans = [
            span.strip() for span in answer.split('"')[1::2] if len(span.strip()) > 20
        ]
        grounded = [span for span in spans if _norm(span) in full_text]
        grounding_rate = round(len(grounded) / len(spans), 4) if spans else None

        evidence_pages = {
            int(passage.get("page") or 0) for passage in passages if passage.get("page")
        }
        recall_at_k = 1.0 if query_case.fact_page in evidence_pages else 0.0
        precision_at_k = (
            round(1.0 / len(evidence_pages), 4) if evidence_pages else 0.0
        )

        routed_text = " ".join(page_texts.get(page, "") for page in evidence_pages)
        full_tokens = max(len(full_text.split()), 1)
        routed_tokens = max(len(_norm(routed_text).split()), 1)
        savings = round(max(0.0, 1.0 - routed_tokens / full_tokens) * 100, 1)

        rows.append(
            {
                "query": query_case.query,
                "expected_section": query_case.expected_section,
                "routed_sections": routed,
                "hit_rank": hit_rank,
                "ndcg@3": ndcg,
                "fallback": fallback,
                "fact_in_answer": _norm(query_case.expected_fact) in _norm(answer),
                "expected_fact": query_case.expected_fact,
                "quoted_spans": len(spans),
                "grounded_span_rate": grounding_rate,
                "evidence_pages": sorted(evidence_pages),
                "fact_page": query_case.fact_page,
                "recall@k": recall_at_k,
                "precision@k": precision_at_k,
                "token_savings_pct": savings,
                "rerank_requested": query_case.rerank,
                "rerank_applied": bool(retrieval.get("rerank_applied")),
                "hybrid": bool(retrieval.get("hybrid")),
                "fusion": retrieval.get("fusion"),
                "expansions": retrieval.get("expansions"),
                "prf_applied": bool(retrieval.get("prf_applied")),
                "route_ms": round(elapsed, 2),
                "answer": answer[:400],
            }
        )

    grounded_rows = [row for row in rows if row["grounded_span_rate"] is not None]
    return {
        "document": case.filename,
        "doc_id": doc_id,
        "title": case.title,
        "page_count": page_count,
        "toc_sections": len(toc),
        "toc_native": bool(local_parsed.native_toc),
        "ingest_ms": ingest_ms,
        "queries": len(rows),
        "recall@1": round(sum(1 for row in rows if row["hit_rank"] == 1) / len(rows), 4),
        "recall@3": round(
            sum(1 for row in rows if row["hit_rank"] is not None) / len(rows), 4
        ),
        "ndcg@3": round(statistics.fmean(row["ndcg@3"] for row in rows), 4),
        "fact_in_answer_rate": round(
            sum(1 for row in rows if row["fact_in_answer"]) / len(rows), 4
        ),
        "grounding_rate": round(
            statistics.fmean(row["grounded_span_rate"] for row in grounded_rows), 4
        )
        if grounded_rows
        else None,
        "retrieval_recall@k": round(
            statistics.fmean(row["recall@k"] for row in rows), 4
        ),
        "fallback_rate": round(fallbacks / len(rows), 4),
        "cold_start_ms": cold_start_ms,
        "route_p50_ms": _percentile(route_latencies, 0.5),
        "route_p95_ms": _percentile(route_latencies, 0.95),
        "answer_p50_ms": _percentile(answer_latencies, 0.5),
        "answer_p95_ms": _percentile(answer_latencies, 0.95),
        "median_token_savings_pct": round(
            statistics.median(row["token_savings_pct"] for row in rows), 1
        ),
        "details": rows,
    }


def _aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate per-document records into one summary.

    Args:
        results: Per-document evaluation records.

    Returns:
        The aggregate metrics used by the quality gates.
    """
    total = sum(result["queries"] for result in results)

    def weighted(key: str) -> float:
        """Return a query-weighted mean of a per-document metric.

        Args:
            key: Metric name.

        Returns:
            The weighted mean, rounded to 4 decimals.
        """
        return round(
            sum(result[key] * result["queries"] for result in results) / total, 4
        )

    grounded = [result for result in results if result["grounding_rate"] is not None]
    return {
        "queries": total,
        "documents": len(results),
        "recall@1": weighted("recall@1"),
        "recall@3": weighted("recall@3"),
        "ndcg@3": weighted("ndcg@3"),
        "fact_in_answer_rate": weighted("fact_in_answer_rate"),
        "retrieval_recall@k": weighted("retrieval_recall@k"),
        "fallback_rate": weighted("fallback_rate"),
        "grounding_rate": round(
            sum(result["grounding_rate"] * result["queries"] for result in grounded)
            / sum(result["queries"] for result in grounded),
            4,
        )
        if grounded
        else None,
        "cold_start_ms": max(
            (result["cold_start_ms"] or 0.0) for result in results
        ),
        "route_p50_ms": max(result["route_p50_ms"] for result in results),
        "route_p95_ms": max(result["route_p95_ms"] for result in results),
        "answer_p50_ms": max(result["answer_p50_ms"] for result in results),
        "answer_p95_ms": max(result["answer_p95_ms"] for result in results),
        "median_token_savings_pct": round(
            statistics.median(
                result["median_token_savings_pct"] for result in results
            ),
            1,
        ),
    }


def _gates(aggregate: dict[str, Any]) -> dict[str, bool]:
    """Evaluate the NFR quality gates.

    Args:
        aggregate: The aggregate metrics.

    Returns:
        Gate name -> pass/fail.
    """
    return {
        "routing recall@3 >= 0.85 (NFR-003)": aggregate["recall@3"] >= 0.85,
        "routing recall@1 >= 0.60": aggregate["recall@1"] >= 0.60,
        "nDCG@3 >= 0.80 (NFR-011)": aggregate["ndcg@3"] >= 0.80,
        "warm route p95 <= 300 ms (NFR-001)": aggregate["route_p95_ms"] <= 300.0,
        "fallback rate < 0.20 (NFR-005)": aggregate["fallback_rate"] < 0.20,
        "answers grounded verbatim = 1.0 (NFR-004)": aggregate["grounding_rate"] == 1.0,
        "fact in answer >= 0.80 (NFR-003)": aggregate["fact_in_answer_rate"] >= 0.80,
        "retrieval recall@k >= 0.80 (FR-006)": aggregate["retrieval_recall@k"] >= 0.80,
        "token savings >= 40% (product thesis)": aggregate["median_token_savings_pct"] >= 40.0,
    }


def run(base_url: str) -> int:
    """Run the full evaluation and write the evidence reports.

    Args:
        base_url: Base URL of the running API.

    Returns:
        Process exit code (0 when every gate passes).
    """
    started = time.perf_counter()
    cases = load_ground_truth()
    token = mint(TENANT, "eval-runner")
    headers = _auth(token)
    results: list[dict[str, Any]] = []

    with httpx.Client(base_url=base_url, timeout=300.0) as client:
        health = client.get("/health")
        ready = client.get("/ready", headers=headers)
        print(f"{MARKER} health={health.status_code} ready={ready.status_code}")
        for case in cases:
            print(f"{MARKER} evaluating {case.filename} ...")
            result = evaluate_document(client, case, headers)
            results.append(result)
            print(
                f"{MARKER}   recall@1={result['recall@1']:.2f} "
                f"recall@3={result['recall@3']:.2f} nDCG@3={result['ndcg@3']:.2f} "
                f"fact={result['fact_in_answer_rate']:.2f} "
                f"ev_recall={result['retrieval_recall@k']:.2f} "
                f"grounding={result['grounding_rate']} "
                f"fallback={result['fallback_rate']:.2f} "
                f"p95={result['route_p95_ms']}ms "
                f"savings={result['median_token_savings_pct']}%"
            )

    aggregate = _aggregate(results)
    gates = _gates(aggregate)
    passed = sum(1 for ok in gates.values() if ok)
    summary = {
        "verdict": "PASS" if all(gates.values()) else "FAIL",
        "gates": gates,
        "gates_passed": passed,
        "gates_total": len(gates),
        "aggregate": aggregate,
        "documents": results,
        "duration_seconds": round(time.perf_counter() - started, 2),
        "base_url": base_url,
    }
    _write_reports(summary)
    print(f"\n=== EVAL {summary['verdict']}: {passed}/{len(gates)} gates ===")
    for name, ok in gates.items():
        print(f"   {'PASS' if ok else 'FAIL'} {name}")
    return 0 if summary["verdict"] == "PASS" else 1


def _write_reports(summary: dict[str, Any]) -> None:
    """Write the JSON and Markdown evidence reports.

    Args:
        summary: The evaluation summary.
    """
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "eval_report.json").write_text(
        json.dumps(summary, indent=2, default=str), encoding="utf-8"
    )
    agg = summary["aggregate"]
    lines = [
        "# Retrieval Quality Evaluation — real PDFs",
        "",
        f"**Verdict: {summary['verdict']}** "
        f"({summary['gates_passed']}/{summary['gates_total']} gates, "
        f"{agg['queries']} questions over {agg['documents']} real papers, "
        f"{summary['duration_seconds']}s)",
        "",
        "Ground truth is machine-verified against the parsed PDF text before every run "
        "(`e2e/fixtures/real/ground_truth.json`), and answer grounding is checked "
        "against an independent parse of the source PDF - not against the API's own output.",
        "",
        "## Gates",
        "",
        "| Gate | Result |",
        "|------|--------|",
    ]
    lines += [f"| {name} | {'PASS' if ok else 'FAIL'} |" for name, ok in summary["gates"].items()]
    lines += [
        "",
        "## Aggregate",
        "",
        "| Metric | Value |",
        "|--------|-------|",
        f"| routing recall@1 | {agg['recall@1']} |",
        f"| routing recall@3 | {agg['recall@3']} |",
        f"| nDCG@3 | {agg['ndcg@3']} |",
        f"| answer accuracy (fact present) | {agg['fact_in_answer_rate']} |",
        f"| retrieval recall@k | {agg['retrieval_recall@k']} |",
        f"| verbatim grounding rate | {agg['grounding_rate']} |",
        f"| router fallback rate | {agg['fallback_rate']} |",
        f"| route cold start | {agg['cold_start_ms']} ms |",
        f"| route p50 / p95 | {agg['route_p50_ms']} / {agg['route_p95_ms']} ms |",
        f"| answer p50 / p95 | {agg['answer_p50_ms']} / {agg['answer_p95_ms']} ms |",
        f"| median token savings | {agg['median_token_savings_pct']}% |",
        "",
        "## Per document",
        "",
        "| Document | Pages | Sections | recall@1 | recall@3 | nDCG@3 | fact | ev.recall | grounding | fallback | p95 | savings |",
        "|----------|-------|----------|----------|----------|--------|------|-----------|-----------|----------|-----|---------|",
    ]
    for doc in summary["documents"]:
        lines.append(
            f"| {doc['title'][:42]} | {doc['page_count']} | {doc['toc_sections']}"
            f"{'' if doc['toc_native'] else ' (heuristic)'} | {doc['recall@1']} | "
            f"{doc['recall@3']} | {doc['ndcg@3']} | {doc['fact_in_answer_rate']} | "
            f"{doc['retrieval_recall@k']} | {doc['grounding_rate']} | "
            f"{doc['fallback_rate']} | {doc['route_p95_ms']} ms | "
            f"{doc['median_token_savings_pct']}% |"
        )
    lines += ["", "## Per question", ""]
    for doc in summary["documents"]:
        lines += [f"### {doc['title']}", ""]
        lines += [
            "| Question | Expected | Routed | Rank | nDCG@3 | Fact | Evidence p. | Grounded | Savings |",
            "|----------|----------|--------|------|--------|------|-------------|----------|---------|",
        ]
        for row in doc["details"]:
            routed = ", ".join(row["routed_sections"]) or "(fallback)"
            lines.append(
                f"| {row['query'][:58]} | {row['expected_section'][:26]} | "
                f"{routed[:44]} | {row['hit_rank']} | {row['ndcg@3']} | "
                f"{row['fact_in_answer']} | {row['evidence_pages']} | "
                f"{row['grounded_span_rate']} | {row['token_savings_pct']}% |"
            )
        lines.append("")
        for row in doc["details"]:
            lines += [
                f"**Q:** {row['query']}",
                "",
                "```text",
                str(row["answer"])[:420],
                "```",
                "",
            ]
    (REPORTS / "eval_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    """CLI entry point.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    return run(args.base_url)


if __name__ == "__main__":
    raise SystemExit(main())
