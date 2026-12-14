"""The pass-budget calculator must refuse a pass that cannot finish (rule 7).

Four Sprint-4 dev passes were started against a 500-request-per-day free tier and died
partway through; each one wasted the quota it was measuring with. The arithmetic that
should have stopped them is pinned here: one router call per case (plus one per hierarchy
stage), one generation call per case, and one judge call per judged claim.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from pass_budget import load_cases, parse_sizes, project, render, verdicts  # noqa: E402

SIZES_TABLE = """split: dev   documents with a usable TOC: 2   budget: 12000 tokens
documents whose whole-TOC prompt exceeds the budget: 1

doc                            sections   whole-TOC   largest stage   stages
big-doc                            300      41,311           1,932        2
small-doc                            6         900             900        0

largest prompt sent WITHOUT the hierarchy: 41,311 tokens
largest prompt sent WITH the hierarchy:     1,932 tokens
documents routed: 2 of 2 (100%)
"""


def _case(doc_id: str, answer: str = "Alpha is 1. Beta is 2. Gamma is 3.") -> dict:
    return {
        "case_id": f"{doc_id}-01",
        "doc_id": doc_id,
        "qtype": "factoid",
        "scope_tokens": 1000,
        "answer": answer,
    }


def test_parse_sizes_reads_every_document_and_skips_the_footer(tmp_path: Path) -> None:
    """Footer lines must not become documents (an empty prefix once matched them all)."""
    table = tmp_path / "sizes.txt"
    table.write_text(SIZES_TABLE, encoding="utf-8")

    sizes = parse_sizes(table)

    assert set(sizes) == {"big-doc", "small-doc"}
    assert sizes["big-doc"]["stages"] == 2
    assert sizes["big-doc"]["largest"] == 1932
    assert sizes["small-doc"]["stages"] == 0


def test_project_counts_hierarchy_stages_as_extra_router_requests(tmp_path: Path) -> None:
    """A document that needs two hierarchy stages costs two router calls per case."""
    table = tmp_path / "sizes.txt"
    table.write_text(SIZES_TABLE, encoding="utf-8")
    sizes = parse_sizes(table)
    outcomes = [_case("big-doc"), _case("big-doc"), _case("small-doc")]

    projection = project(outcomes, sizes, judge_sample=0.30)

    assert projection["cases"] == 3
    assert projection["router_requests"] == 2 + 2 + 1
    assert projection["generation_requests"] == 3
    assert projection["hierarchy_cases"] == 2
    # 2 judged answers x 3 claims per answer (sentence split of the answer text)
    assert projection["judged_answers"] == 1
    assert projection["claims_per_answer"] == 3.0


def test_project_flags_cases_without_a_measured_prompt_size(tmp_path: Path) -> None:
    """A case whose document has no size row is counted as one router call, and said so."""
    table = tmp_path / "sizes.txt"
    table.write_text(SIZES_TABLE, encoding="utf-8")

    projection = project([_case("unknown-doc")], parse_sizes(table), judge_sample=0.0)

    assert projection["missing_sizes"] == 1
    assert projection["router_requests"] == 1


def test_verdict_is_cannot_finish_above_the_daily_cap(tmp_path: Path) -> None:
    """The 500/day free tier must produce a hard stop above it."""
    table = tmp_path / "sizes.txt"
    table.write_text(SIZES_TABLE, encoding="utf-8")
    outcomes = [_case("small-doc") for _ in range(729)]

    projection = project(outcomes, parse_sizes(table), judge_sample=0.30)
    rows = verdicts(projection, 500)
    text = "\n".join(render(projection, rows, "dev"))

    assert dict((role, verdict) for role, _, verdict in rows)["router"].startswith(
        "CANNOT FINISH"
    )
    assert "verdict: CANNOT FINISH" in text


def test_no_cap_supplied_does_not_claim_a_pass_fits(tmp_path: Path) -> None:
    """Without a cap the table must say so instead of implying the pass is safe."""
    table = tmp_path / "sizes.txt"
    table.write_text(SIZES_TABLE, encoding="utf-8")

    projection = project([_case("small-doc")], parse_sizes(table), judge_sample=0.0)
    rows = verdicts(projection, None)

    assert all("no cap supplied" == verdict for _, _, verdict in rows)


def test_load_cases_rejects_a_results_file_without_outcomes(tmp_path: Path) -> None:
    """An empty results file must fail loudly, not size a pass as zero requests."""
    results = tmp_path / "results.json"
    results.write_text(json.dumps({"summary": {}, "outcomes": []}), encoding="utf-8")

    try:
        load_cases(results)
    except SystemExit as exc:
        assert "no outcomes" in str(exc)
    else:  # pragma: no cover - the assertion below is the point
        raise AssertionError("an empty results file was accepted")
