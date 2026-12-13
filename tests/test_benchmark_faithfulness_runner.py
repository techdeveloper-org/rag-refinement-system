"""Runner-level faithfulness reporting (Sprint 3, Step 1b).

The metric module is tested on its own; this pins how the runner *reports* it:

* claims aggregate across cases into one proportion with a 95 % CI;
* a run where every answer refused reports ``n == 0`` -- the gate row then says
  "not measured", never "PASS" on an empty denominator (the Sprint-2 hole);
* citation precision is reported separately and is "not measured" when the
  answers cite nothing;
* the gate table applies the 0.90 faithfulness threshold.
"""

from __future__ import annotations

from typing import Any

import pytest
from benchmark import runner
from benchmark.stages import CaseOutcome, DocumentStage


def _outcome(
    case_id: str,
    *,
    claims: int = 4,
    supported: int = 4,
    citations: int = 4,
    precise: int = 4,
    judged: int = 0,
    answerable: bool = True,
) -> CaseOutcome:
    """Build a synthetic outcome carrying faithfulness counts."""
    return CaseOutcome(
        case_id=case_id,
        doc_id=f"doc-{case_id}",
        qtype="factual" if answerable else "unanswerable",
        mode="evidence",
        domain="ml",
        language="en",
        question=f"question {case_id}",
        fallback=False,
        routed_ids=["001"],
        recall_at_1=True,
        recall_at_3=True,
        coverage=1.0,
        snippet_hit=True,
        correct=True,
        refused=not answerable,
        answer="an answer",
        faith_claims_total=claims,
        faith_claims_supported=supported,
        faith_claims_uncited=0,
        faith_claims_judged=judged,
        citation_total=citations,
        citation_precise=precise,
    )


def test_claims_aggregate_with_a_confidence_interval() -> None:
    """Faithfulness is supported claims / claims, over all cases in the run."""
    summary = runner._summary_block([_outcome("a"), _outcome("b", claims=4, supported=2)])
    assert summary["faithfulness"]["successes"] == 6
    assert summary["faithfulness"]["n"] == 8
    assert summary["faithfulness"]["p"] == pytest.approx(0.75)
    assert summary["faithfulness"]["ci95_low"] < 0.75 < summary["faithfulness"]["ci95_high"]


def test_a_run_with_no_claims_is_not_measured() -> None:
    """Every answer refused => no claims => the gate cannot pass by default."""
    summary = runner._summary_block([_outcome("a", claims=0, supported=0, citations=0, precise=0)])
    assert summary["faithfulness"]["n"] == 0
    rows = {row[0]: row for row in runner._gate_rows(summary)}
    assert rows["faithfulness"][2] == "not measured"
    assert rows["faithfulness"][3] == "N/A"


def test_citation_precision_is_not_measured_without_citations() -> None:
    """Uncited answers leave citation precision undefined, not 0 and not 1."""
    summary = runner._summary_block([_outcome("a", citations=0, precise=0)])
    assert summary["citation_precision"]["n"] == 0


def test_gate_fails_below_the_threshold_and_passes_above() -> None:
    """The 0.90 faithfulness gate reads the measured value, not the target."""
    low = runner._summary_block(
        [_outcome(f"c{index}", claims=10, supported=8) for index in range(10)]
    )
    high = runner._summary_block(
        [_outcome(f"c{index}", claims=10, supported=10) for index in range(10)]
    )
    low_rows = {row[0]: row for row in runner._gate_rows(low)}
    high_rows = {row[0]: row for row in runner._gate_rows(high)}
    assert low_rows["faithfulness"][3] == "FAIL"
    assert high_rows["faithfulness"][3] == "PASS"


def test_judged_claims_are_counted_separately() -> None:
    """The report says how many verdicts came from the model judge."""
    summary = runner._summary_block([_outcome("a", judged=3)])
    assert summary["faithfulness_detail"]["judged_claims"] == 3


def test_sections_with_context_carries_the_passage_text() -> None:
    """The faithfulness check must see the same passage text the generator saw."""
    stage = DocumentStage(
        doc_id="doc-1",
        page_count=2,
        toc=[
            {
                "section_id": "001",
                "title": "2.3 Interest Rate Risk",
                "page_start": 1,
                "page_end": 2,
                "summary": "limits",
                "level": 2,
            }
        ],
        pages=["First page text.", "Second page text."],
    )
    sections: list[dict[str, Any]] = runner._sections_with_context(
        stage, [{"section_id": "001", "confidence": 0.9}]
    )
    assert sections[0]["section_id"] == "001"
    assert sections[0]["title"] == "2.3 Interest Rate Risk"
    assert "First page text." in sections[0]["context"]
    assert "Second page text." in sections[0]["context"]
