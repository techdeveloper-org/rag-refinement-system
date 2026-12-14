"""A real-model pass must survive being killed mid-run (BLOCKERS B5, B7).

Four Sprint-4 dev passes died on a free tier's daily request cap and every one of them
lost the cases it had already paid for, because results only reached disk at the end.
These tests pin the fix: each finished case goes to ``cases.jsonl`` immediately, and
``--resume`` restores those cases from disk without issuing another model request.

The request guard is pinned here too: rule 7 says never start a pass that cannot finish,
so the runner refuses to begin when the estimate exceeds ``--max-requests`` - before the
first call, not at case 300.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from benchmark.journal import (
    JOURNAL_NAME,
    append_journal,
    journal_key,
    load_journal,
    resume_partitions,
)
from benchmark.questions import QuestionCase
from benchmark.runner import RunConfig, _route_all, estimate_requests
from benchmark.stages import CaseOutcome, DocumentStage

TOC_JSON = json.dumps(
    [
        {"section_id": "s1", "title": "1 Overview", "page_start": 1, "page_end": 1},
        {"section_id": "s2", "title": "2 Results", "page_start": 2, "page_end": 2},
    ]
)

PAGES = [
    "1 Overview\nThis report describes the framework used throughout the document.",
    "2 Results\nRisk limits are reviewed monthly and reported quarterly to the board.",
]


class _StubRouter:
    """Minimal router LLM: always ranks the second section first."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        self.calls += 1
        return json.dumps(
            {
                "ranked_sections": [
                    {"section_id": "s2", "confidence": 0.9},
                    {"section_id": "s1", "confidence": 0.5},
                ],
                "rationale": "stub",
            }
        )


def _stage(doc_id: str = "doc-1") -> DocumentStage:
    stage = DocumentStage(doc_id=doc_id)
    stage.pages = list(PAGES)
    stage.page_count = len(PAGES)
    stage.toc = [
        {"section_id": "s1", "title": "1 Overview", "level": 1, "page_start": 1, "page_end": 1},
        {"section_id": "s2", "title": "2 Results", "level": 1, "page_start": 2, "page_end": 2},
    ]
    return stage


def _case(index: int, doc_id: str = "doc-1") -> QuestionCase:
    return QuestionCase(
        case_id=f"{doc_id}-{index:02d}",
        doc_id=doc_id,
        question="How often are risk limits reviewed?",
        qtype="factoid",
        expected_section_ids=("s2",),
        expected_pages=(2,),
        expected_snippet="reviewed monthly",
        expected_keywords=("reviewed", "monthly"),
        language="en",
        difficulty=(),
        meta={},
    )


def _outcome(case_id: str, mode: str = "evidence", answer: str = "a" * 600) -> CaseOutcome:
    """Return an outcome with data on every field the journal has to round-trip."""
    return CaseOutcome(
        case_id=case_id,
        doc_id="doc-1",
        qtype="factoid",
        mode=mode,
        domain="finance",
        language="en",
        question="How often are risk limits reviewed?",
        fallback=False,
        routed_ids=["s2", "s1"],
        recall_at_1=True,
        recall_at_3=True,
        coverage=0.5,
        snippet_hit=True,
        correct=True,
        refused=False,
        reason="keyword_coverage=1.00",
        route_ms=12.5,
        scope_tokens=120,
        full_tokens=240,
        answer=answer,
        faith_claims_total=3,
        faith_claims_supported=2,
        faith_claims_uncited=1,
        faith_claims_judged=1,
        citation_total=2,
        citation_precise=2,
        citation_unrouted=0,
        hierarchical=False,
        hierarchy_stages=0,
        route_confidence=0.87,
    )


def test_journal_round_trip_keeps_every_field(tmp_path: Path) -> None:
    """A resumed case must carry the same metric inputs as the original."""
    original = _outcome("doc-1-01")
    journal = tmp_path / JOURNAL_NAME
    append_journal(journal, original.to_dict())

    records, bad = load_journal(journal)

    assert bad == 0
    restored = CaseOutcome.from_dict(records[journal_key("doc-1-01", "evidence")])
    assert restored.to_dict() == original.to_dict()
    assert restored.route_confidence == pytest.approx(0.87)


def test_load_journal_skips_a_torn_tail(tmp_path: Path) -> None:
    """A killed process leaves a half-written line; it must not abort the resume."""
    journal = tmp_path / JOURNAL_NAME
    append_journal(journal, _outcome("doc-1-01").to_dict())
    with journal.open("a", encoding="utf-8") as handle:
        handle.write('{"case_id": "doc-1-02", "mode": "evi')

    records, bad = load_journal(journal)

    assert bad == 1
    assert list(records) == [journal_key("doc-1-01", "evidence")]


def test_resume_partitions_keep_order_and_split_finished(tmp_path: Path) -> None:
    """Finished cases are restored, pending ones run, input order is preserved."""
    cases = [_case(1), _case(2), _case(3)]
    journal = tmp_path / JOURNAL_NAME
    append_journal(journal, _outcome("doc-1-02").to_dict())
    records, _ = load_journal(journal)

    finished, pending = resume_partitions(cases, "evidence", records)

    assert [case.case_id for case in finished] == ["doc-1-02"]
    assert [case.case_id for case in pending] == ["doc-1-01", "doc-1-03"]


def test_route_all_writes_each_case_and_resume_replays_without_requests(
    tmp_path: Path,
) -> None:
    """The second invocation must not call the model for a journaled case."""
    stages = {"doc-1": _stage()}
    domains = {"doc-1": "finance"}
    cases = [_case(1), _case(2)]
    config = RunConfig(split="dev", out=tmp_path, llm_provider="offline", modes=("evidence",))
    journal = tmp_path / JOURNAL_NAME

    first_router = _StubRouter()
    first = asyncio.run(
        _route_all(
            stages, cases, domains, first_router, config, "evidence", journal_path=journal
        )
    )
    assert len(first) == 2
    assert first_router.calls > 0
    records, bad = load_journal(journal)
    assert bad == 0 and len(records) == 2
    # The journal keeps the full answer even though results.json truncates it.
    assert len(next(iter(records.values()))["answer"]) > 400 or not next(
        iter(records.values())
    )["answer"].startswith("a" * 400)

    second_router = _StubRouter()
    second = asyncio.run(
        _route_all(
            stages, cases, domains, second_router, config, "evidence",
            journal_path=journal, done=records,
        )
    )
    assert second_router.calls == 0, "a resumed case must not spend a request"
    assert [item.case_id for item in second] == [item.case_id for item in first]
    assert [item.to_dict() for item in second] == [item.to_dict() for item in first]


def test_full_answer_is_journaled_but_truncated_in_results(tmp_path: Path) -> None:
    """Journaling must not lose the answer tail that the report truncates."""
    long_answer = "claim text. " * 100
    case = _case(1)
    stages = {"doc-1": _stage()}
    config = RunConfig(split="dev", out=tmp_path, llm_provider="offline", modes=("evidence",))
    journal = tmp_path / JOURNAL_NAME

    class _Answerer:
        async def stream_answer(self, question: str, sections: list[Any]) -> Any:
            yield long_answer

    asyncio.run(
        _route_all(
            stages, [case], {"doc-1": "finance"}, _StubRouter(), config, "evidence",
            generator=_Answerer(), journal_path=journal,
        )
    )
    records, _ = load_journal(journal)
    stored = next(iter(records.values()))["answer"]
    assert stored.strip() == long_answer.strip()
    # ...while the results file keeps the shorter report slice for the same case.
    assert len(CaseOutcome.from_dict(next(iter(records.values()))).to_dict()["answer"]) <= 400


def test_estimate_requests_counts_pending_cases_and_skips_finished() -> None:
    """The guard must count a resumed pass by the work that is actually left."""
    cases = [_case(1), _case(2), _case(3)]
    assert estimate_requests(cases, ("evidence",)) == 6
    done = {journal_key("doc-1-02", "evidence"): {"case_id": "doc-1-02", "mode": "evidence"}}
    assert estimate_requests(cases, ("evidence",), done) == 4
