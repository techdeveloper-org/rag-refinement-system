"""Tests for splitting coarse chapter-level TOC entries at numbered clauses (A2).

Failure A2 in the Sprint-2 taxonomy ("wrong section", 44% of failures) happens when
a document's TOC stops at chapter level: the router picks the right chapter and the
answer cites the wrong clause inside it. These tests pin the fix's contract: clause
headings inside a coarse entry become sections, the page ranges stay contiguous,
disjoint and exactly covering the original span, and anything that does not look
like real structure is left alone.

Every test is offline and synthetic - no PDF, no model.
"""

from __future__ import annotations

import pytest

from ingestion.parser import Page, ParsedDocument
from ingestion.toc_extractor import (
    TocEntry,
    _clause_order,
    extract_toc,
    split_coarse_entries,
)


@pytest.fixture(autouse=True)
def _enable_split(monkeypatch: pytest.MonkeyPatch) -> None:
    """Enable the (default-off) split for these tests; they test the mechanism."""
    monkeypatch.setenv("TOC_SPLIT_COARSE_CLAUSES", "1")


def _doc(pages: list[str], native_toc: tuple[tuple[int, str, int], ...]) -> ParsedDocument:
    """Build a parsed document from page texts plus a bookmark TOC."""
    return ParsedDocument(
        page_count=len(pages),
        pages=tuple(Page(number=index + 1, text=text) for index, text in enumerate(pages)),
        native_toc=native_toc,
        content_hash="test",
    )


def _statute_pages(clauses_per_page: dict[int, str], total: int) -> list[str]:
    """Return page texts where the given pages start with a clause heading."""
    pages = [f"Body text of page {number} with ordinary prose." for number in range(1, total + 1)]
    for page_no, heading in clauses_per_page.items():
        pages[page_no - 1] = f"{heading}\nLong body paragraph of the clause." 
    return pages


def _assert_tiles(entries: tuple[TocEntry, ...], start: int, end: int) -> None:
    """Assert the entries exactly tile ``start..end`` contiguously."""
    assert entries[0].page_start == start
    assert entries[-1].page_end == end
    for current, following in zip(entries, entries[1:], strict=False):
        assert current.page_start <= current.page_end
        assert current.page_end == following.page_start - 1


def test_splits_a_coarse_chapter_at_decimal_clause_headings() -> None:
    """A 14-page chapter with 4 clause headings becomes 4 sections (+ intro)."""
    pages = _statute_pages(
        {
            5: "4.1 Scope of the rules",
            8: "4.2 Limits on exposure",
            11: "4.3 Reporting",
            13: "4.4 Review",
        },
        total=16,
    )
    entries = (
        TocEntry(level=1, title="Introduction", page_start=1, page_end=4),
        TocEntry(level=1, title="Chapter 4 Obligations", page_start=5, page_end=16),
    )
    split = split_coarse_entries(entries, pages)
    titles = [entry.title for entry in split]
    assert "4.2 Limits on exposure" in titles
    assert "4.3 Reporting" in titles
    assert "Chapter 4 Obligations" not in titles  # the first clause starts on page 5
    assert len(split) == 1 + 4
    _assert_tiles(split, 1, 16)
    by_title = {entry.title: entry for entry in split}
    assert by_title["4.2 Limits on exposure"].page_start == 8
    assert by_title["4.2 Limits on exposure"].page_end == 10
    assert by_title["4.2 Limits on exposure"].level == 2


def test_keeps_an_intro_entry_when_the_first_clause_starts_later() -> None:
    """Pages before the first clause stay with the original chapter title."""
    pages = _statute_pages(
        {12: "Article 1 Purpose", 15: "Article 2 Scope", 18: "Article 3 Duties"}, total=20
    )
    entries = (TocEntry(level=1, title="Part One", page_start=10, page_end=20),)
    split = split_coarse_entries(entries, pages)
    assert split[0].title == "Part One"
    assert (split[0].page_start, split[0].page_end) == (10, 11)
    assert split[1].title == "Article 1 Purpose"
    _assert_tiles(split, 10, 20)


def test_short_entries_are_not_split() -> None:
    """A 3-page entry is already granular enough; it is returned untouched."""
    pages = _statute_pages({1: "1.1 Alpha", 2: "1.2 Beta", 3: "1.3 Gamma"}, total=3)
    entries = (TocEntry(level=1, title="Chapter 1", page_start=1, page_end=3),)
    assert split_coarse_entries(entries, pages) == entries


def test_entries_with_children_are_not_split() -> None:
    """A chapter that already has sub-entries must not gain a second layer."""
    pages = _statute_pages({3: "3.1 Alpha", 4: "3.2 Beta", 5: "3.3 Gamma"}, total=12)
    entries = (
        TocEntry(level=1, title="Chapter 3", page_start=1, page_end=12),
        TocEntry(level=2, title="3.1 Alpha", page_start=3, page_end=3),
        TocEntry(level=2, title="3.2 Beta", page_start=4, page_end=4),
        TocEntry(level=2, title="3.3 Gamma", page_start=5, page_end=12),
    )
    assert split_coarse_entries(entries, pages) == entries


def test_too_few_clause_headings_means_no_split() -> None:
    """Two headings are a coincidence in a long chapter, not structure."""
    pages = _statute_pages({3: "4.1 Scope", 9: "4.2 Limits"}, total=12)
    entries = (TocEntry(level=1, title="Chapter 4", page_start=1, page_end=12),)
    assert split_coarse_entries(entries, pages) == entries


def test_decreasing_numbers_do_not_split() -> None:
    """A cross-reference run (5.1 then 5.1 again, or a lower number) is not structure."""
    pages = _statute_pages(
        {2: "5.3 Later", 4: "5.1 Earlier", 6: "5.2 Middle", 8: "5.3 Later"}, total=10
    )
    entries = (TocEntry(level=1, title="Chapter 5", page_start=1, page_end=10),)
    split = split_coarse_entries(entries, pages)
    # Only the strictly ascending run 5.3 -> (nothing higher) survives, i.e. 1 heading.
    assert split == entries


def test_section_3b_style_headings_are_recognised() -> None:
    """``Section 3(b)`` style labels split as well as decimals."""
    pages = _statute_pages(
        {2: "Section 1(a) Fees", 4: "Section 2(b) Records", 6: "Section 3(b) Review"}, total=8
    )
    entries = (TocEntry(level=1, title="Rules", page_start=1, page_end=8),)
    split = split_coarse_entries(entries, pages)
    assert [entry.title for entry in split] == [
        "Rules",
        "Section 1(a) Fees",
        "Section 2(b) Records",
        "Section 3(b) Review",
    ]
    _assert_tiles(split, 1, 8)


def test_extract_toc_splits_coarse_native_bookmarks() -> None:
    """The split is applied by ``extract_toc`` itself (Scenario A), not only by tests."""
    pages = _statute_pages(
        {9: "9.1 Registration", 11: "9.2 Inspection", 13: "9.3 Penalties"}, total=15
    )
    doc = _doc(pages, ((1, "Preliminaries", 1), (1, "Chapter 9 Enforcement", 7)))
    result = extract_toc(doc)
    assert result.scenario == "A"
    titles = [entry.title for entry in result.entries]
    assert "9.2 Inspection" in titles
    _assert_tiles(result.entries, 1, 15)


def test_every_original_page_is_covered_exactly() -> None:
    """No page is lost or duplicated by the split (the interval-map invariant)."""
    pages = _statute_pages(
        {2: "2.1 A", 4: "2.2 B", 6: "2.3 C", 9: "3.1 D", 11: "3.2 E", 13: "3.3 F"},
        total=14,
    )
    entries = (
        TocEntry(level=1, title="One", page_start=1, page_end=1),
        TocEntry(level=1, title="Two", page_start=2, page_end=7),
        TocEntry(level=1, title="Three", page_start=8, page_end=14),
    )
    split = split_coarse_entries(entries, pages)
    covered: list[int] = []
    for entry in split:
        covered.extend(range(entry.page_start, entry.page_end + 1))
    assert covered == list(range(1, 15))


@pytest.mark.parametrize(
    ("labelled", "decimal", "expected"),
    [
        (None, "4.2.1", (4, 2, 1)),
        ("12", None, (12,)),
        ("IV", None, (1, 5)),
        ("nonsense", None, ()),
        (None, None, ()),
    ],
)
def test_clause_order_parses_the_numbering_schemes(
    labelled: str | None, decimal: str | None, expected: tuple[int, ...]
) -> None:
    """The ordering key understands decimals, arabic labels and roman numerals."""
    assert _clause_order(labelled, decimal) == expected


def test_switch_defaults_off_and_can_be_turned_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The split is off unless enabled: the offline dev measurement was flat."""
    pages = _statute_pages({5: "4.1 Scope", 8: "4.2 Limits", 11: "4.3 Reporting"}, total=14)
    entries = (TocEntry(level=1, title="Chapter 4", page_start=1, page_end=14),)
    monkeypatch.delenv("TOC_SPLIT_COARSE_CLAUSES", raising=False)
    assert split_coarse_entries(entries, pages) == entries
    monkeypatch.setenv("TOC_SPLIT_COARSE_CLAUSES", "1")
    assert len(split_coarse_entries(entries, pages)) > 1
    monkeypatch.setenv("TOC_SPLIT_COARSE_CLAUSES", "false")
    assert split_coarse_entries(entries, pages) == entries
