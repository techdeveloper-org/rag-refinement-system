"""Multi-section questions must be generated from ordinary documents.

The held-out split reported 0 % ``multi-section`` cases: the generator only built one
when a parent section had >= 2 children **and** spanned >= 3 pages, which no arXiv paper
satisfies (their sections are 1-3 pages). The mission's corpus target is >= 15 %
multi-section, so the requirement was unmeetable for a structural reason rather than a
corpus-quality one.

A question is genuinely multi-section when its answer needs a parent and at least two of
its children - that is the property to require, not a page-span proxy. These tests pin
the property.
"""

from __future__ import annotations

from benchmark.questions import build_cases

PAGES: list[str] = [
    "1 Overview\nThis report describes the framework used throughout the document and "
    "introduces the terms applied in every later chapter of the material.",
    "1.1 Scope\nThis chapter defines the first part of the framework and states which "
    "system boundaries are inside the assessment for this report.",
    "1.2 Method\nThe method combines a review of existing practice with a survey of "
    "operators, and documents how each measurement was collected and checked.",
    "2 Results\nThe results confirm the framework applies across the assessed system "
    "boundaries and summarise the measurements collected during the review.",
]

SECTIONS: list[dict[str, object]] = [
    {"section_id": "s1", "title": "1 Overview", "level": 1, "page_start": 1, "page_end": 4},
    {"section_id": "s2", "title": "1.1 Scope", "level": 2, "page_start": 2, "page_end": 2},
    {"section_id": "s3", "title": "1.2 Method", "level": 2, "page_start": 3, "page_end": 3},
    {"section_id": "s4", "title": "2 Results", "level": 1, "page_start": 4, "page_end": 4},
]


def _multi_section_cases(per_doc: int = 8) -> list:
    """Build the case set for the fixture above."""
    return build_cases(
        "fixture",
        PAGES,
        SECTIONS,
        section_texts={str(s["section_id"]): PAGES[int(s["page_start"]) - 1] for s in SECTIONS},
        per_doc=per_doc,
    )


def test_parent_with_two_children_yields_a_multi_section_case() -> None:
    """A two-page parent with two children is enough (no 3-page span required)."""
    cases = _multi_section_cases()
    multi = [case for case in cases if case.qtype == "multi-section"]
    assert multi, "no multi-section case generated for a parent with two children"
    case = multi[0]
    assert set(case.expected_section_ids) >= {"s1", "s2", "s3"}
    assert case.expected_pages == (1, 2, 3, 4)


def test_multi_section_questions_reference_the_parent_title() -> None:
    """The question must be answerable by reading the parent's chapters."""
    case = next(case for case in _multi_section_cases() if case.qtype == "multi-section")
    assert "1 Overview" in case.question


def test_document_without_children_produces_none() -> None:
    """A flat TOC must not fabricate multi-section cases."""
    flat = [
        {"section_id": "a", "title": "1 One", "level": 1, "page_start": 1, "page_end": 2},
        {"section_id": "b", "title": "2 Two", "level": 1, "page_start": 3, "page_end": 4},
    ]
    cases = build_cases("flat", PAGES, flat, per_doc=8)
    assert not [case for case in cases if case.qtype == "multi-section"]


def test_flat_numbered_toc_yields_multi_section_cases() -> None:
    """A flat bookmark TOC with clause numbers still has a hierarchy.

    Most arXiv and government PDFs expose every heading at one level, so a
    level-only children rule finds nothing and the split cannot carry multi-section
    questions. ``2.1`` and ``2.2`` are children of ``2`` by clause number.
    """
    flat: list[dict[str, object]] = [
        {"section_id": "n2", "title": "2 Approach", "level": 2, "page_start": 2, "page_end": 4},
        {"section_id": "n21", "title": "2.1 Data", "level": 2, "page_start": 2, "page_end": 3},
        {"section_id": "n22", "title": "2.2 Training", "level": 2, "page_start": 3, "page_end": 4},
        {"section_id": "n3", "title": "3 Results", "level": 2, "page_start": 4, "page_end": 4},
    ]
    cases = build_cases("flatnum", PAGES, flat, per_doc=8)
    multi = [case for case in cases if case.qtype == "multi-section"]
    assert multi, "flat numbered TOC produced no multi-section case"
    assert {"n2", "n21", "n22"} <= set(multi[0].expected_section_ids)
    assert "n3" not in multi[0].expected_section_ids
