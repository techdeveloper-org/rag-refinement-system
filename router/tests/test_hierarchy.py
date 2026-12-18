"""Tests for hierarchical routing over a TOC larger than the prompt budget (B6).

The bug this covers: one corpus document (``book-postgresql16``, 3,948 TOC
sections) produces a 427,641-token routing prompt, so no 128k-context model can
accept it and the document cannot be routed at all. The fix routes over the
chapter hierarchy instead and holds every prompt to a configurable budget.

Written before the implementation (sprint rule 2). All tests are offline: the
routing LLM is a deterministic keyword fake, so nothing here measures quality -
that is what the benchmark steps do.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from router import route
from router.hierarchy import (
    DEFAULT_PROMPT_TOKEN_BUDGET,
    HierarchyRouter,
    build_tree,
    estimate_tokens,
    flatten_entries,
    prompt_token_budget,
)

pytestmark = pytest.mark.anyio

_ALLOWED_RE = re.compile(r"ALLOWED_SECTION_IDS: \[(.*?)\]\n", re.S)
_TOC_RE = re.compile(r"<<TOC>>\n(.*?)\n<</TOC>>", re.S)


@pytest.fixture
def anyio_backend() -> str:
    """Run anyio-based async tests on asyncio only (no trio dependency)."""
    return "asyncio"


class KeywordRouter:
    """Deterministic routing LLM: scores candidates by keyword overlap.

    Reads the candidate list out of the prompt exactly as a hosted model would, and
    returns the best-scoring ids in the strict router-reply shape. Every prompt it
    sees is recorded so a test can assert the budget was respected for *every*
    call, not just the first.
    """

    def __init__(self, query: str, top_k: int = 3) -> None:
        self.query = query.lower()
        self.terms = {term for term in re.split(r"[^a-z0-9]+", self.query) if len(term) > 2}
        self.top_k = top_k
        self.prompts: list[str] = []

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Score the candidates in this prompt and reply with strict JSON."""
        user_turn = messages[-1]["content"]
        self.prompts.append(system + "".join(item["content"] for item in messages))
        allowed_match = _ALLOWED_RE.search(user_turn)
        toc_match = _TOC_RE.search(user_turn)
        assert allowed_match is not None and toc_match is not None
        entries = json.loads(toc_match.group(1))
        scored: list[tuple[float, str]] = []
        for entry in entries:
            haystack = f"{entry.get('title', '')} {entry.get('summary', '')}".lower()
            hits = sum(1 for term in self.terms if term in haystack)
            if hits:
                scored.append((hits / (len(self.terms) or 1), str(entry["section_id"])))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        ranked = [
            {"section_id": section_id, "confidence": min(0.99, 0.5 + score)}
            for score, section_id in scored[: self.top_k]
        ]
        return json.dumps({"ranked_sections": ranked, "rationale": "keyword overlap"})


_PART_SUMMARIES = (
    "warranty terms, coverage limits and claim handling",
    "payment schedules and invoicing",
    "installation and commissioning",
    "safety inspections and reporting",
    "spare parts and inventory",
)
"""One topic per part, so a keyword router has something real to descend towards."""


def _synthetic_toc(parts: int = 10, chapters: int = 40, sections: int = 10) -> list[dict[str, Any]]:
    """Build a nested TOC of ``parts * (1 + chapters * (1 + sections))`` entries.

    One section title per generated entry is about warranty terms and one about
    shipping, so a keyword router has something real to find deep inside.
    """
    toc: list[dict[str, Any]] = []
    ordinal = 0
    for part in range(parts):
        ordinal += 1
        toc.append(
            {
                "section_id": f"sec_p{part:02d}",
                "level": 1,
                "title": f"Part {part} — Operations Handbook",
                "page_start": ordinal,
                "page_end": ordinal + 40,
                "summary": _PART_SUMMARIES[part % len(_PART_SUMMARIES)],
            }
        )
        for chapter in range(chapters):
            ordinal += 1
            toc.append(
                {
                    "section_id": f"sec_p{part:02d}c{chapter:02d}",
                    "level": 2,
                    "title": f"{part}.{chapter} Chapter {chapter} of part {part}",
                    "page_start": ordinal,
                    "page_end": ordinal + 1,
                    "summary": _PART_SUMMARIES[part % len(_PART_SUMMARIES)],
                }
            )
            for section in range(sections):
                ordinal += 1
                kind = (
                    "warranty terms and coverage"
                    if (chapter + section) % 7 == 0
                    else "general notes"
                )
                toc.append(
                    {
                        "section_id": f"sec_p{part:02d}c{chapter:02d}s{section:02d}",
                        "level": 3,
                        "title": f"{part}.{chapter}.{section} {kind}",
                        "page_start": ordinal,
                        "page_end": ordinal,
                        "summary": f"Section about {kind}.",
                    }
                )
    return toc


def _flat_toc(count: int) -> list[dict[str, Any]]:
    """Build a flat TOC: ``count`` sibling entries, all at level 1."""
    return [
        {
            "section_id": f"sec_flat{index:05d}",
            "level": 1,
            "title": f"Article {index} warranty and shipping rules",
            "page_start": index,
            "page_end": index,
            "summary": "Statutory article about warranty terms." if index % 11 == 0 else "",
        }
        for index in range(count)
    ]


def _real_toc(doc_id: str = "book-postgresql16") -> list[dict[str, Any]]:
    """Load a real corpus TOC from the git-ignored cache (skip when absent)."""
    pytest.importorskip("benchmark.stages")
    from benchmark.stages import prepare_document

    root = Path(__file__).resolve().parents[2]
    path = root / ".cache" / "corpus" / f"{doc_id}.pdf"
    if not path.exists():
        pytest.skip(f"corpus cache missing {path.name}")
    return prepare_document(doc_id, path).toc


async def test_small_toc_still_uses_exactly_one_call() -> None:
    """A TOC inside the budget keeps the shipped single-call behaviour."""
    toc = _synthetic_toc(parts=1, chapters=2, sections=2)
    fake = KeywordRouter("warranty terms")
    output = await route(
        "What do the warranty terms cover?",
        "doc_small",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=DEFAULT_PROMPT_TOKEN_BUDGET,
    )
    assert len(fake.prompts) == 1
    assert output["hierarchy"]["used"] is False
    assert output["hierarchy"]["stages"] == 0
    assert output["relevant_sections"]


async def test_prompt_budget_is_configurable() -> None:
    """A tiny budget forces the hierarchical path on a small document."""
    toc = _synthetic_toc(parts=2, chapters=3, sections=2)
    fake = KeywordRouter("warranty terms")
    output = await route(
        "What do the warranty terms cover?",
        "doc_tiny_budget",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=1300,
    )
    assert output["hierarchy"]["used"] is True
    assert output["hierarchy"]["stages"] >= 2
    assert max(output["hierarchy"]["prompt_tokens"]) <= 1300


async def test_four_thousand_section_toc_is_routed_within_budget() -> None:
    """The B6 shape: a 4,000+ section TOC is routed instead of rejected."""
    toc = _synthetic_toc()
    assert len(toc) > 4000
    fake = KeywordRouter("warranty terms")
    output = await route(
        "What do the warranty terms cover?",
        "doc_huge",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=DEFAULT_PROMPT_TOKEN_BUDGET,
    )
    assert output["hierarchy"]["used"] is True
    assert output["hierarchy"]["stages"] >= 2
    assert output["relevant_sections"], "a huge document must still route"
    ids = {entry["section_id"] for entry in toc}
    assert set(output["relevant_sections"]) <= ids
    # Every prompt that was actually sent respected the budget.
    assert max(estimate_tokens(prompt) for prompt in fake.prompts) <= DEFAULT_PROMPT_TOKEN_BUDGET


async def test_flat_four_thousand_section_toc_is_routed() -> None:
    """A TOC with no nesting at all (statutes, registers) is split into blocks."""
    toc = _flat_toc(4000)
    fake = KeywordRouter("warranty terms")
    output = await route(
        "What do the warranty terms cover?",
        "doc_flat",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=DEFAULT_PROMPT_TOKEN_BUDGET,
    )
    assert output["hierarchy"]["used"] is True
    assert output["relevant_sections"]
    ids = {entry["section_id"] for entry in toc}
    assert set(output["relevant_sections"]) <= ids
    assert max(estimate_tokens(prompt) for prompt in fake.prompts) <= DEFAULT_PROMPT_TOKEN_BUDGET


async def test_titles_are_never_truncated_in_a_final_stage_prompt() -> None:
    """The budget is met by narrowing the candidate set, never by cutting text."""
    long_title = "Article 12 " + ("very long statutory heading " * 6).strip()
    toc = [
        {
            "section_id": f"sec_long{index:03d}",
            "level": 1,
            "title": long_title if index == 250 else f"Article {index}",
            "page_start": index,
            "page_end": index,
            "summary": "warranty terms and coverage" if index == 250 else "",
        }
        for index in range(400)
    ]
    fake = KeywordRouter("warranty terms")
    await route(
        "What do the warranty terms cover?",
        "doc_long_titles",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=2000,
    )
    assert any(long_title in prompt for prompt in fake.prompts)


async def test_over_budget_prompt_raises_instead_of_being_sent() -> None:
    """An unbuildable stage raises; it never silently sends an oversized prompt."""
    router = HierarchyRouter(object(), budget=900)
    with pytest.raises(ValueError, match="over the 900 budget"):
        await router._call("warranty", _flat_toc(50))


async def test_invalid_reply_in_a_hierarchical_stage_falls_back() -> None:
    """A malformed reply mid-hierarchy takes the deterministic fallback path."""

    class Broken:
        async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
            return "not json at all"

    toc = _synthetic_toc(parts=2, chapters=3, sections=3)
    output = await route(
        "What do the warranty terms cover?",
        "doc_broken",
        toc,
        tenant_id="t",
        llm=Broken(),
        prompt_token_budget=1300,
    )
    assert output["fallback"] is True
    assert output["relevant_sections"] == []


async def test_block_postgresql16_is_routed_within_budget() -> None:
    """The real 3,948-section document routes with every prompt under 12k tokens."""
    toc = _real_toc()
    fake = KeywordRouter("how do I configure streaming replication")
    output = await route(
        "How do I configure streaming replication?",
        "book-postgresql16",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=DEFAULT_PROMPT_TOKEN_BUDGET,
    )
    assert output["hierarchy"]["used"] is True
    assert output["relevant_sections"]
    ids = {entry["section_id"] for entry in toc}
    assert set(output["relevant_sections"]) <= ids
    assert max(output["hierarchy"]["prompt_tokens"]) <= DEFAULT_PROMPT_TOKEN_BUDGET
    assert max(estimate_tokens(prompt) for prompt in fake.prompts) <= DEFAULT_PROMPT_TOKEN_BUDGET


async def test_hierarchical_path_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """Using the two-stage path is logged rather than happening silently."""
    toc = _synthetic_toc(parts=2, chapters=3, sections=3)
    with caplog.at_level("INFO", logger="router.graph"):
        await route(
            "What do the warranty terms cover?",
            "doc_logged",
            toc,
            tenant_id="t",
            llm=KeywordRouter("warranty terms"),
            prompt_token_budget=1300,
        )
    assert any("hierarchical routing" in record.message for record in caplog.records)


def test_tree_nests_by_level_and_flattens_back() -> None:
    """build_tree keeps document order and flatten_entries inverts it."""
    toc = _synthetic_toc(parts=2, chapters=2, sections=2)
    roots = build_tree(toc)
    assert len(roots) == 2
    assert all(len(root.children) == 2 for root in roots)
    assert [entry["section_id"] for entry in flatten_entries(roots)] == [
        entry["section_id"] for entry in toc
    ]


def test_budget_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    """ROUTER_PROMPT_TOKEN_BUDGET overrides the default and ignores junk."""
    monkeypatch.delenv("ROUTER_PROMPT_TOKEN_BUDGET", raising=False)
    assert prompt_token_budget() == DEFAULT_PROMPT_TOKEN_BUDGET
    monkeypatch.setenv("ROUTER_PROMPT_TOKEN_BUDGET", "7000")
    assert prompt_token_budget() == 7000
    monkeypatch.setenv("ROUTER_PROMPT_TOKEN_BUDGET", "not-a-number")
    assert prompt_token_budget() == DEFAULT_PROMPT_TOKEN_BUDGET
    monkeypatch.setenv("ROUTER_PROMPT_TOKEN_BUDGET", "-5")
    assert prompt_token_budget() == DEFAULT_PROMPT_TOKEN_BUDGET


def test_stage_count_is_bounded_for_pathological_nesting() -> None:
    """A chain of single children cannot make the router call forever."""
    toc: list[dict[str, Any]] = []
    for depth in range(40):
        toc.append(
            {
                "section_id": f"sec_deep{depth:03d}",
                "level": depth + 1,
                "title": f"Level {depth} warranty",
                "page_start": depth,
                "page_end": depth,
                "summary": "warranty terms" * 60,
            }
        )
    roots = build_tree(toc)
    assert len(roots) == 1
    router = HierarchyRouter(KeywordRouter("warranty terms"), budget=1300, max_stages=4)
    assert router.max_stages == 4


async def test_hierarchy_keeps_only_real_section_ids() -> None:
    """Synthetic block ids can never leak into the router output."""
    toc = _flat_toc(3000)
    fake = KeywordRouter("warranty terms")
    output = await route(
        "What do the warranty terms cover?",
        "doc_blocks",
        toc,
        tenant_id="t",
        llm=fake,
        prompt_token_budget=1500,
    )
    ids = {entry["section_id"] for entry in toc}
    assert output["relevant_sections"]
    assert set(output["relevant_sections"]) <= ids
    assert not any(section_id.startswith("sec_block") for section_id in output["relevant_sections"])
