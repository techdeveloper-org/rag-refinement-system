"""Tests for the benchmark runner's reporting layer.

The runner is the component that turns measurements into evidence, so its arithmetic and
its artefacts are tested directly: a wrong summary would be a fabricated number, which is
the one thing this project must never ship.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from benchmark import runner
from benchmark.manifest import CorpusEntry, CorpusManifest
from benchmark.metrics import bootstrap_diff, mcnemar, proportion, wilson_interval
from benchmark.stages import CaseOutcome


def _outcome(
    case_id: str,
    *,
    mode: str = "evidence",
    qtype: str = "factual",
    recall1: bool = True,
    recall3: bool = True,
    correct: bool = True,
    refused: bool = False,
    fallback: bool = False,
    scope: int = 2_000,
    full: int = 10_000,
    domain: str = "ml",
    route_ms: float = 30.0,
) -> CaseOutcome:
    """Build one synthetic outcome (no document text)."""
    return CaseOutcome(
        case_id=case_id,
        doc_id=f"doc-{case_id}",
        qtype=qtype,
        mode=mode,
        domain=domain,
        language="en",
        question=f"question {case_id}",
        fallback=fallback,
        routed_ids=["s1", "s2"],
        recall_at_1=recall1,
        recall_at_3=recall3,
        coverage=0.8,
        snippet_hit=recall3,
        correct=correct,
        refused=refused,
        route_ms=route_ms,
        scope_tokens=scope,
        full_tokens=full,
        answer="an answer",
    )


class TestStatistics:
    """The statistics helpers used in the report."""

    def test_proportion_handles_the_empty_case(self) -> None:
        estimate = proportion(0, 0)
        assert estimate.p == 0.0
        assert estimate.n == 0

    def test_wilson_interval_brackets_the_point_estimate(self) -> None:
        low, high = wilson_interval(64, 121)
        assert 0.0 <= low < 64 / 121 < high <= 1.0

    def test_wilson_interval_is_wide_for_tiny_samples(self) -> None:
        low, high = wilson_interval(1, 2)
        assert low < 0.2 and high > 0.8

    def test_mcnemar_reports_no_discordant_pairs(self) -> None:
        result = mcnemar([True, False], [True, False])
        assert result["p_value"] == pytest.approx(1.0)

    def test_mcnemar_is_significant_for_a_lopsided_split(self) -> None:
        baseline = [False] * 43 + [True] * 43
        candidate = [True] * 43 + [True] * 43
        result = mcnemar(baseline, candidate)
        assert result["b_only"] == 43
        assert result["a_only"] == 0
        assert result["p_value"] < 0.001

    def test_mcnemar_rejects_unpaired_sequences(self) -> None:
        with pytest.raises(ValueError):
            mcnemar([True], [True, False])

    def test_bootstrap_diff_of_identical_samples_is_zero(self) -> None:
        flags = [1.0, 0.0, 1.0, 1.0, 0.0]
        result = bootstrap_diff(flags, flags, iterations=200, seed=7)
        assert result["diff"] == pytest.approx(0.0)


class TestSummaryArithmetic:
    """Shortening outcomes into the summary block."""

    def test_summary_counts_answerable_and_refusal_cases(self) -> None:
        outcomes = [
            _outcome("a"),
            _outcome("b", recall1=False, recall3=False, correct=False),
            _outcome("c", qtype="unanswerable", refused=True, correct=True),
        ]
        summary = runner._summary_block(outcomes)
        assert summary["cases"] == 3
        assert summary["answerable"] == 2
        assert summary["refusal_cases"] == 1
        assert summary["recall_at_1"]["successes"] == 1
        assert summary["refusal_rate"]["successes"] == 1

    def test_token_reduction_uses_routed_cases_only(self) -> None:
        outcomes = [
            _outcome("a", scope=2_500, full=10_000),
            _outcome("b", scope=0, full=10_000),  # not routed: excluded
        ]
        block = runner._token_reduction(outcomes)
        assert block["n"] == 1
        assert block["median_reduction"] == pytest.approx(0.75)

    def test_percentile_is_nearest_rank_and_empty_safe(self) -> None:
        assert runner._percentile([], 0.5) == 0.0
        assert runner._percentile([1.0, 2.0, 3.0], 0.5) == 2.0
        assert runner._percentile([1.0, 2.0, 3.0], 0.95) == 3.0

    def test_subset_filters_by_attribute(self) -> None:
        outcomes = [
            _outcome("a", mode="evidence"),
            _outcome("b", mode="router_only"),
        ]
        assert len(runner._subset(outcomes, mode="evidence")) == 1

    def test_compare_modes_produces_a_paired_test(self) -> None:
        baseline = [_outcome(f"c{i}", mode="router_only", recall1=i % 2 == 0) for i in range(10)]
        candidate = [_outcome(f"c{i}", mode="evidence", recall1=True) for i in range(10)]
        comparison = runner._compare_modes({"router_only": baseline, "evidence": candidate})
        assert comparison["baseline"] == "router_only"
        assert comparison["candidate"] == "evidence"
        block = comparison["recall_at_1"]
        assert block["candidate"] >= block["baseline"]
        assert block["mcnemar"]["b_only"] >= 1

    def test_gate_rows_mark_unmet_gates(self) -> None:
        summary = runner._summary_block(
            [_outcome("a", recall1=False, recall3=False, correct=False)]
        )
        rows = runner._gate_rows(summary)
        assert rows, "the report must always list the gates"
        verdicts = {verdict for *_rest, verdict in rows}
        assert verdicts & {"PASS", "FAIL"}


class TestArtifacts:
    """The four files a run writes."""

    def _write(self, tmp_path: Path, outcomes: list[CaseOutcome]) -> Path:
        manifest = CorpusManifest(
            entries=[
                CorpusEntry(
                    id="doc-a",
                    url="https://example.test/a.pdf",
                    licence="CC-BY-4.0",
                    sha256="0" * 64,
                )
            ],
            path=tmp_path / "manifest.json",
        )
        summary = runner._summary_block([o for o in outcomes if o.mode == "evidence"])
        stage_table = [
            {
                "doc_id": "doc-a",
                "page_count": 12,
                "scenario": "text",
                "sections": 4,
                "parse_ms": 123.0,
                "toc_success": True,
            }
        ]
        breakdown = {
            "by_domain": {"ml": summary},
            "by_qtype": {"factual": summary},
            "by_mode": {"evidence": summary},
            "mode_comparison": {},
        }
        runner._write_report(
            out=tmp_path / "run",
            config=runner.RunConfig(split="heldout", out=tmp_path / "run"),
            manifest=manifest,
            stage_table=stage_table,
            summary=summary,
            breakdown=breakdown,
            outcomes=outcomes,
            missing=["doc-missing"],
            elapsed=1.5,
        )
        return tmp_path / "run"

    def test_all_four_files_exist(self, tmp_path: Path) -> None:
        out = self._write(tmp_path, [_outcome("a"), _outcome("b", correct=False)])
        for name in ("report.md", "results.json", "failures.csv", "stages.json"):
            assert (out / name).is_file(), name

    def test_report_is_marked_offline(self, tmp_path: Path) -> None:
        out = self._write(tmp_path, [_outcome("a")])
        report = (out / "report.md").read_text(encoding="utf-8")
        assert "OFFLINE" in report
        assert "Quality gates" in report
        assert "doc-missing" in report

    def test_results_json_round_trips_the_outcomes(self, tmp_path: Path) -> None:
        out = self._write(tmp_path, [_outcome("a"), _outcome("b", mode="router_only")])
        payload = json.loads((out / "results.json").read_text(encoding="utf-8"))
        assert payload["split"] == "heldout"
        assert len(payload["outcomes"]) == 2
        assert payload["providers"]["llm_provider"] == "offline"

    def test_failures_csv_contains_only_failures(self, tmp_path: Path) -> None:
        out = self._write(
            tmp_path,
            [
                _outcome("pass"),
                _outcome("fail", recall3=False, correct=False, fallback=True),
            ],
        )
        with (out / "failures.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        assert [row["case_id"] for row in rows] == ["fail"]

    def test_stages_json_is_the_per_document_stage_table(self, tmp_path: Path) -> None:
        out = self._write(tmp_path, [_outcome("a")])
        stages = json.loads((out / "stages.json").read_text(encoding="utf-8"))
        assert isinstance(stages, list)
        assert stages[0]["doc_id"] == "doc-a"
        assert stages[0]["toc_success"] is True


class TestCli:
    """Argument parsing of the runner entry point."""

    def test_build_router_defaults_to_deterministic(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_COMPAT_API_KEY", raising=False)
        llm = runner.build_router_llm("")
        assert llm is not None
