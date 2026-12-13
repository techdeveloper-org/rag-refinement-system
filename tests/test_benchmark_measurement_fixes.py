"""Pins three measurement fixes found by the FIRST real-model run (Sprint 3).

The pilot on a hosted model (Groq, `openai/gpt-oss-120b`) exposed errors in the
measurement rather than in the system; fixing them is not a gate change:

1. **Answer correctness was extractive-only.** The rule required a literal keyword, so a
   correct paraphrase ("the models were *trained*") failed against the keyword
   "training". Stemming now applies to both sides, for every provider, threshold
   unchanged at 0.70 (ADR-0020).
2. **The report labelled a hosted run "offline".** `llm_provider` came from the CLI
   argument only, not from `$LLM_PROVIDER`, so a real-model report carried the offline
   warning banner. It now resolves the provider the run actually used.
3. **A citation to a section the router never sent was counted as "uncited".** That is a
   different, worse failure (citing from memory), so it is counted separately as
   `citations_unrouted`.
"""

from __future__ import annotations

from typing import Any

import pytest
from benchmark.faithfulness import measure_faithfulness
from benchmark.runner import _gate_rows, _summary_block
from benchmark.stages import CaseOutcome, keyword_covered, score_answer, stem


class _Case:
    """Minimal stand-in for ``benchmark.questions.QuestionCase``."""

    def __init__(
        self,
        keywords: list[str],
        qtype: str = "factoid",
        span: str = "",
    ) -> None:
        """Build a case with the given expected keywords."""
        self.qtype = qtype
        self.expected_keywords = keywords
        self.meta: dict[str, Any] = {"answer_span": span}


def test_stem_collapses_inflections() -> None:
    """Inflected forms share a stem; unrelated words do not."""
    assert stem("training") == stem("trained") == "train"
    assert stem("limits") == "limit"
    assert stem("machine") == "machine"
    assert stem("quarterly") != stem("monthly")


def test_paraphrased_answer_counts_as_correct() -> None:
    """The pilot failure: a correct paraphrase scored 0.29 keyword coverage."""
    case = _Case(["hardware", "schedule", "trained", "machine"])
    answer = (
        "The 'Hardware and Schedule' section (Section 5.2) discusses the hardware used "
        "for training and the training schedule."
    )
    scored = score_answer(case, answer, refused=False)
    assert scored["correct"] is True
    assert "keyword_coverage=0.75" in scored["reason"]


def test_wrong_answer_still_fails() -> None:
    """Stemming must not turn a wrong answer into a pass."""
    case = _Case(["hardware", "schedule", "trained", "machine", "quantization"])
    answer = "The risks section describes interest rate limits and audit cadence."
    assert score_answer(case, answer, refused=False)["correct"] is False


def test_keyword_covered_requires_a_whole_token_match() -> None:
    """Substring noise inside a larger token is not a match (except literal containment)."""
    assert keyword_covered("train", "pre training procedure") is True
    assert keyword_covered("rain", "pre training procedure") is False


def test_citation_to_a_section_that_was_never_routed_is_counted_separately() -> None:
    """The model cited 'Hardware and Schedule' but the router sent three other sections."""
    sections = [
        {"section_id": "001", "title": "5 Training", "context": "Training regime."},
        {"section_id": "002", "title": "6 Results", "context": "Results."},
    ]
    answer = (
        "Hardware choices are described in Section 5.2. "
        "\u3010Hardware and Schedule pp. 7-7\u3011"
    )
    result = measure_faithfulness(answer, sections)
    assert result.citations_total == 0
    assert result.citations_unrouted == 1
    assert result.claims_uncited == 1


def test_unrouted_citations_reach_the_report() -> None:
    """The harness reports the count, so a memory-citing model is visible."""
    outcome = CaseOutcome(
        case_id="c1",
        doc_id="d1",
        qtype="factoid",
        mode="evidence",
        domain="ml",
        language="en",
        question="q",
        fallback=False,
        routed_ids=["001"],
        correct=True,
        citation_total=1,
        citation_precise=1,
        citation_unrouted=2,
    )
    summary = _summary_block([outcome])
    assert summary["faithfulness_detail"]["unrouted_citations"] == 2
    assert {row[0] for row in _gate_rows(summary)} >= {"faithfulness"}


def test_provider_triple_reports_the_real_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hosted run must never be labelled 'offline' in its own report."""
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    from benchmark.runner import _answer_generator_name
    from benchmark.stages import resolve_llm_provider

    assert resolve_llm_provider(None) == "openai_compat"
    assert "build_generation(openai_compat)" in _answer_generator_name(None)
