"""TOC extraction tests for STORY-009 (Scenarios A/B/C, AC-002).

Asserts native-bookmark extraction (A), heuristic header detection with the
injectable LLM-refine hook (B), no-structure fallback (C), and that page ranges
are contiguous, non-overlapping, and end at total_pages.
"""

from __future__ import annotations

from ingestion.parser import Page, ParsedDocument, TextBlock
from ingestion.toc_extractor import (
    TocEntry,
    _derive_page_ranges,
    _detect_numbered_clauses,
    _merge_drop_caps,
    extract_toc,
    normalize_heading_title,
)


def test_scenario_a_uses_native_bookmarks(scenario_a_doc: ParsedDocument) -> None:
    """Native bookmarks route to Scenario A with correct level/title/pages."""
    result = extract_toc(scenario_a_doc)

    assert result.scenario == "A"
    assert result.fallback_only is False
    titles = [entry.title for entry in result.entries]
    assert titles == ["Introduction", "Methods", "Data Collection", "Conclusion"]


def test_scenario_a_page_ranges_contiguous_and_end_at_total(
    scenario_a_doc: ParsedDocument,
) -> None:
    """Scenario A page ranges are contiguous and the last ends at total_pages."""
    result = extract_toc(scenario_a_doc)
    entries = result.entries

    for current, following in zip(entries, entries[1:], strict=False):
        assert current.page_end == following.page_start - 1
    assert entries[-1].page_end == scenario_a_doc.page_count
    for entry in entries:
        assert entry.page_start <= entry.page_end


def test_scenario_b_detects_heuristic_headers(scenario_b_doc: ParsedDocument) -> None:
    """No bookmarks but large/bold headers route to Scenario B with sections."""
    result = extract_toc(scenario_b_doc)

    assert result.scenario == "B"
    assert result.fallback_only is False
    assert len(result.entries) >= 2
    assert result.entries[-1].page_end == scenario_b_doc.page_count


def test_scenario_b_llm_refiner_hook_is_applied(scenario_b_doc: ParsedDocument) -> None:
    """The injectable LLM refiner can rewrite Scenario B candidate titles."""

    class UppercasingRefiner:
        """Test refiner that uppercases each candidate title."""

        def refine(self, candidates: tuple[TocEntry, ...]) -> tuple[TocEntry, ...]:
            """Return candidates with uppercased titles, ranges unchanged."""
            return tuple(
                TocEntry(
                    level=entry.level,
                    title=entry.title.upper(),
                    page_start=entry.page_start,
                    page_end=entry.page_end,
                )
                for entry in candidates
            )

    result = extract_toc(scenario_b_doc, llm_refiner=UppercasingRefiner())

    assert result.scenario == "B"
    assert all(entry.title == entry.title.upper() for entry in result.entries)


def test_scenario_c_returns_fallback_only(scenario_c_doc: ParsedDocument) -> None:
    """No bookmarks and no header signal route to Scenario C fallback_only."""
    result = extract_toc(scenario_c_doc)

    assert result.scenario == "C"
    assert result.fallback_only is True
    assert result.entries == ()


def test_distinct_titles_sharing_one_start_page_degrade_to_fallback() -> None:
    """Distinct titles that all collapse onto one start page degrade to fallback (ING-A2).

    Two distinct titles both anchored at page 2 carry no usable structure: only one
    section would survive, so emitting it as one giant range spanning the whole
    document would destroy section-level routing granularity and mislead the router.
    Per ING-A2 the page-range derivation reports the degenerate structure by returning
    no entries, so the extractor falls back to whole-document search rather than
    emitting a single misleading section. No inverted/zero range is ever produced.
    """
    raw = [(1, "A", 2), (1, "B", 2)]
    entries = _derive_page_ranges(raw, total_pages=3)

    assert entries == (), "degenerate same-start structure must yield no sections"


def test_cover_and_chapter_both_on_page_one_degrade_to_fallback() -> None:
    """Cover + chapter both on page 1 degrade to fallback, never a zero page_end (ING-A2).

    Two distinct titles both anchored at page 1 are structurally useless: rather than
    drop one and emit the survivor as a single whole-document section (which would
    mislead the router), the derivation reports the degenerate structure by returning
    no entries so the caller takes the no-structure path. No entry with
    ``page_end == 0`` or any other invalid range is ever emitted.
    """
    raw = [(1, "Cover", 1), (1, "Chapter 1", 1)]
    entries = _derive_page_ranges(raw, total_pages=5)

    assert entries == (), "degenerate single-page structure must yield no sections"


def test_all_entries_anchored_page_one_yield_fallback_only() -> None:
    """A native TOC whose entries all anchor page 1 yields fallback_only (ING-A2).

    A mis-paginated PDF whose bookmarks all point at page 1 carries multiple distinct
    titles but no usable page structure. The extractor must degrade to the
    no-structure path (Scenario C, ``fallback_only=True``) so the router falls back to
    full-document search, rather than emitting one giant section spanning the whole
    document and destroying routing granularity.
    """
    pages = tuple(
        Page(number=n, text=" ".join(f"w{n}_{i}" for i in range(120)), blocks=())
        for n in range(1, 4)
    )
    native_toc = ((1, "Cover", 1), (1, "Chapter 1", 1), (1, "Chapter 2", 1))
    doc = ParsedDocument(
        page_count=3, pages=pages, native_toc=native_toc, content_hash=""
    )

    result = extract_toc(doc)

    assert result.fallback_only is True
    assert result.scenario == "C"
    assert result.entries == ()


def test_out_of_order_raw_toc_keeps_content_and_leaves_no_gap() -> None:
    """An out-of-order raw TOC keeps every distinct-start section with no coverage gap.

    ING-A1: a legitimately earlier-page section appearing after a later-page one
    (``[(1, "A", 5), (1, "B", 2)]``) must be reordered by the stable-sort survivor
    filter, not dropped. All distinct-start sections survive with valid, strictly
    disjoint ranges; coverage is contiguous from page 1 to ``total_pages`` so no page
    is left uncovered. This is a genuinely multi-section document (distinct start
    pages), so it does NOT degrade to fallback.
    """
    raw = [(1, "A", 5), (1, "B", 2)]
    entries = _derive_page_ranges(raw, total_pages=8)

    titles = {entry.title for entry in entries}
    assert titles == {"A", "B"}, "no distinct-start section may be dropped"

    starts = [entry.page_start for entry in entries]
    assert starts == sorted(starts), "sections must be reordered by start page"

    covered: list[int] = []
    for entry in entries:
        assert entry.page_start >= 1
        assert entry.page_start <= entry.page_end
        assert entry.page_end <= 8
        covered.extend(range(entry.page_start, entry.page_end + 1))

    assert covered == sorted(set(covered)), "ranges overlap across sections"
    # Issue #273 fixed: when no bookmark anchors page 1, the first section is
    # extended back to page 1 so the front matter is still chunked (otherwise it
    # could never be retrieved or cited).
    assert covered == list(range(1, 9)), "every page must belong to a section"
    assert entries[-1].page_end == 8, "last section must end at total_pages"


class TestHeadingTitleNormalisation:
    """PDF text glues the section number to its title; the TOC must not."""

    def test_number_and_title_are_separated(self) -> None:
        assert normalize_heading_title("3.1Experimental Setup") == "3.1 Experimental Setup"
        assert normalize_heading_title("1Introduction") == "1 Introduction"
        assert normalize_heading_title("AAmbiguity in QA") == "A Ambiguity in QA"

    def test_already_spaced_titles_are_untouched(self) -> None:
        assert normalize_heading_title("2.1 Models") == "2.1 Models"
        assert normalize_heading_title("Encoder and Decoder Stacks") == "Encoder and Decoder Stacks"

    def test_abstract_is_not_split_into_a_bstract(self) -> None:
        assert normalize_heading_title("Abstract") == "Abstract"
        assert normalize_heading_title("References") == "References"

    def test_whitespace_is_collapsed(self) -> None:
        assert normalize_heading_title("  2   Methods ") == "2 Methods"


def _two_column_doc() -> ParsedDocument:
    """A one-page document with two side-by-side headings on the same line band.

    Reproduces the two-column layout that produced inverted TOC order: 3.1 sits in
    the left column slightly BELOW 3.2 in the right column, so sorting by title text
    (or by y alone) puts them in the wrong order.

    Returns:
        A parsed document with the two heading blocks.
    """
    left = TextBlock(
        text="3.1Experimental Setup",
        font_size=10.9,
        font_name="Times-Bold",
        x0=72.0,
        y0=505.0,
        is_bold=True,
    )
    right = TextBlock(
        text="3.2Results and Discussion",
        font_size=10.9,
        font_name="Times-Bold",
        x0=307.0,
        y0=480.0,
        is_bold=True,
    )
    body = TextBlock(
        text="body text " * 40,
        font_size=10.8,
        font_name="Times-Roman",
        x0=72.0,
        y0=600.0,
    )
    page = Page(
        number=6,
        text="3.1Experimental Setup 3.2Results and Discussion",
        blocks=(right, left, body),
        height=842.0,
        width=595.0,
    )
    # A second, earlier heading keeps the structure non-degenerate (a document whose
    # every heading sits on one page is deliberately treated as having no structure).
    cover = Page(
        number=1,
        text="2 Multi-Document Question Answering",
        blocks=(
            TextBlock(
                text="2 Multi-Document Question Answering",
                font_size=12.0,
                font_name="Times-Bold",
                x0=72.0,
                y0=300.0,
                is_bold=True,
            ),
        ),
        height=842.0,
        width=595.0,
    )
    return ParsedDocument(
        page_count=6, pages=(cover, page), native_toc=(), content_hash="x"
    )


def test_two_column_headings_are_ordered_left_to_right() -> None:
    """Left-column heading comes first even though its title sorts later."""
    result = extract_toc(_two_column_doc())

    assert result.scenario == "B"
    titles = [entry.title for entry in result.entries]
    # Reading order: page 1 heading, then page 6 left column, then page 6 right column.
    assert titles == [
        "2 Multi-Document Question Answering",
        "3.1 Experimental Setup",
        "3.2 Results and Discussion",
    ]


def test_question_heading_is_kept() -> None:
    """A section title ending in "?" is a heading, not a sentence of prose."""
    block = TextBlock(
        text="4Why Are Language Models Not Robust?",
        font_size=12.0,
        font_name="Times-Bold",
        x0=72.0,
        y0=300.0,
        is_bold=True,
    )
    body = TextBlock(
        text="body text " * 40,
        font_size=10.8,
        font_name="Times-Roman",
        x0=72.0,
        y0=600.0,
    )
    page = Page(
        number=2,
        text="4Why Are Language Models Not Robust?",
        blocks=(block, body),
        height=842.0,
        width=595.0,
    )
    doc = ParsedDocument(page_count=2, pages=(page,), native_toc=(), content_hash="x")

    titles = [entry.title for entry in extract_toc(doc).entries]
    assert "4 Why Are Language Models Not Robust?" in titles


def test_front_matter_title_and_authors_are_not_sections() -> None:
    """Page 1's title/author block sits in bold display type but is not structure."""
    title = TextBlock(
        text="Lost in the Middle: How Language Models Use Long Contexts",
        font_size=14.3,
        font_name="Times-Bold",
        x0=72.0,
        y0=71.0,
        is_bold=True,
    )
    authors = TextBlock(
        text="Nelson F. Liu Kevin Lin John Hewitt",
        font_size=12.0,
        font_name="Times-Bold",
        x0=72.0,
        y0=108.0,
        is_bold=True,
    )
    abstract = TextBlock(
        text="Abstract",
        font_size=12.0,
        font_name="Times-Bold",
        x0=72.0,
        y0=206.0,
        is_bold=True,
    )
    body = TextBlock(
        text="body text " * 40,
        font_size=10.8,
        font_name="Times-Roman",
        x0=72.0,
        y0=600.0,
    )
    page = Page(
        number=1,
        text="Abstract",
        blocks=(title, authors, abstract, body),
        height=842.0,
        width=595.0,
    )
    doc = ParsedDocument(page_count=1, pages=(page,), native_toc=(), content_hash="x")

    titles = [entry.title for entry in extract_toc(doc).entries]
    assert titles == ["Abstract"]


def test_sections_sharing_a_page_are_all_kept() -> None:
    """A 29-entry outline must not collapse to 12 because sections share pages."""
    raw = [
        (1, "2 Methods", 3),
        (2, "2.1 Models", 3),
        (2, "2.2 Retriever: DPR", 3),
        (2, "2.3 Generator: BART", 3),
        (2, "2.5 Decoding", 4),
        (1, "3 Experiments", 5),
    ]

    entries = _derive_page_ranges(raw, total_pages=5)

    assert [entry.title for entry in entries] == [
        "2 Methods",
        "2.1 Models",
        "2.2 Retriever: DPR",
        "2.3 Generator: BART",
        "2.5 Decoding",
        "3 Experiments",
    ]
    for entry in entries:
        assert 1 <= entry.page_start <= entry.page_end <= 5
    # Siblings on one page keep that page; the next later start closes the range.
    assert (entries[1].page_start, entries[1].page_end) == (3, 3)
    assert entries[-1].page_end == 5


def test_front_matter_page_is_covered_when_no_bookmark_anchors_page_one() -> None:
    """Pages before the first bookmark still belong to the first section."""
    entries = _derive_page_ranges([(1, "1 Introduction", 3), (1, "2 Methods", 5)], 6)

    assert entries[0].page_start == 1
    covered: list[int] = []
    for entry in entries:
        covered.extend(range(entry.page_start, entry.page_end + 1))
    assert covered == list(range(1, 7))


class TestGazetteLayout:
    """Statutes and gazettes have no bold headings - only margin notes and chapters."""

    @staticmethod
    def _doc() -> ParsedDocument:
        """Build a gazette-style page: body column plus a marginal section title.

        Returns:
            A parsed document resembling the DPDP Act layout (body x0=117, notes at
            x0=58, chapter markers at body size).
        """
        body = TextBlock(
            text="1. (1) This Act may be called the Digital Personal Data Protection Act.",
            font_size=10.0,
            font_name="Times-Roman",
            x0=117.0,
            y0=698.0,
        )
        note = TextBlock(
            text="Short title and commencement.",
            font_size=8.0,
            font_name="Times-Roman",
            x0=58.0,
            y0=698.0,
        )
        chapter = TextBlock(
            text="CHAPTER II",
            font_size=10.0,
            font_name="Times-Roman",
            x0=273.0,
            y0=270.0,
        )
        note2 = TextBlock(
            text="Grounds for processing personal data.",
            font_size=8.0,
            font_name="Times-Roman",
            x0=58.0,
            y0=308.0,
        )
        pages = (
            Page(number=1, text=body.text, blocks=(body, note), height=842.0, width=595.0),
            Page(
                number=2,
                text=chapter.text,
                blocks=(chapter, note2, body),
                height=842.0,
                width=595.0,
            ),
        )
        return ParsedDocument(page_count=2, pages=pages, native_toc=(), content_hash="x")

    def test_marginal_note_becomes_a_section(self) -> None:
        result = extract_toc(self._doc())

        titles = [entry.title for entry in result.entries]
        assert "Short title and commencement." in titles
        assert "Grounds for processing personal data." in titles

    def test_chapter_marker_is_a_top_level_section(self) -> None:
        result = extract_toc(self._doc())

        chapters = [entry for entry in result.entries if entry.title.startswith("CHAPTER")]
        assert [entry.level for entry in chapters] == [1]


class TestDropCapMerge:
    """Gazette layouts emit display initials as their own run."""

    def test_drop_cap_is_rejoined(self) -> None:
        assert _merge_drop_caps("M INISTRY OF LAW") == "MINISTRY OF LAW"
        assert _merge_drop_caps("F IRST SCHEDULE") == "FIRST SCHEDULE"
        assert _merge_drop_caps("T HE GAZETTE") == "THE GAZETTE"

    def test_real_initial_is_preserved(self) -> None:
        assert _merge_drop_caps("A Implementation Details") == "A Implementation Details"

    def test_all_caps_word_is_not_split_back(self) -> None:
        assert (
            normalize_heading_title("MINISTRY OF LAW AND JUSTICE")
            == "MINISTRY OF LAW AND JUSTICE"
        )


class TestNumberedClauseDetection:
    """Notification-style documents number each clause inline instead of heading it."""

    @staticmethod
    def _doc(num_clauses: int) -> ParsedDocument:
        """Build a document whose clauses start at the beginning of each block.

        Args:
            num_clauses: How many numbered clauses to emit.

        Returns:
            A parsed document with one page per two clauses.
        """
        clauses = []
        for number in range(1, num_clauses + 1):
            text = f"{number}. Clause number {number} title. - (1) The body of clause {number}."
            clauses.append(
                TextBlock(
                    text=text,
                    font_size=11.0,
                    font_name="Times-Roman",
                    x0=60.0,
                    y0=100.0 + number * 20,
                )
            )
        page = Page(
            number=1,
            text="\n".join(block.text for block in clauses),
            blocks=tuple(clauses),
            height=842.0,
            width=595.0,
        )
        return ParsedDocument(page_count=1, pages=(page,), native_toc=(), content_hash="x")

    def test_clauses_become_sections(self) -> None:
        entries = _detect_numbered_clauses(self._doc(6))

        assert len(entries) == 6
        assert entries[0].title == "1. Clause number 1 title"

    def test_too_few_clauses_is_not_structure(self) -> None:
        assert _detect_numbered_clauses(self._doc(3)) == ()


class TestDegenerateNativeBookmarks:
    """A lone bookmark on a multi-page document is not structure (held-out gate).

    Measured failure: 3 of 25 held-out documents carried a single native
    bookmark (usually the paper title), were accepted as Scenario A, and
    extracted ONE section for 12-88 pages - failing ``toc_success`` (which
    requires >= 3 sections). ``extract_toc`` now falls through to the
    heuristic path when the native TOC is too thin to route with.
    """

    @staticmethod
    def _page(number: int, blocks: tuple[TextBlock, ...]) -> Page:
        body = " ".join(f"w{number}_{i}" for i in range(130))
        text = "\n".join([b.text for b in blocks] + [body])
        return Page(number=number, text=text, blocks=blocks)

    @classmethod
    def _doc(
        cls,
        native_toc: tuple[tuple[int, str, int], ...],
        page_count: int,
    ) -> ParsedDocument:
        body_size = 10.0
        head_size = 16.0

        def header(text: str) -> TextBlock:
            return TextBlock(
                text=text, font_size=head_size, font_name="Helvetica-Bold",
                x0=72.0, y0=72.0, is_bold=True,
            )

        def body(text: str) -> TextBlock:
            return TextBlock(
                text=text, font_size=body_size, font_name="Helvetica",
                x0=72.0, y0=200.0, is_bold=False,
            )

        pages: list[Page] = []
        for number in range(1, page_count + 1):
            blocks: tuple[TextBlock, ...]
            if number % 2 == 1:
                blocks = (header(f"Chapter {number} findings"), body("body text"))
            else:
                blocks = (body("more body text continues"),)
            pages.append(cls._page(number, blocks))
        return ParsedDocument(
            page_count=page_count, pages=tuple(pages), native_toc=native_toc,
            content_hash="",
        )

    def test_lone_bookmark_degrades_to_heuristics(self) -> None:
        """One bookmark on a 12-page paper must not become one giant section."""
        doc = self._doc(((1, "Sparseout: Controlling Sparsity", 1),), page_count=12)

        result = extract_toc(doc)

        assert result.scenario == "B"
        assert len(result.entries) >= 3

    def test_lone_bookmark_with_no_heuristics_stays_scenario_a(self) -> None:
        """Without header signal the single section still beats Scenario C."""
        uniform = TextBlock(
            text="uniform body line", font_size=10.0, font_name="Times",
            x0=72.0, y0=100.0, is_bold=False,
        )
        pages = tuple(
            Page(
                number=number,
                text=" ".join(f"w{number}_{i}" for i in range(120)),
                blocks=(uniform, uniform),
            )
            for number in range(1, 13)
        )
        doc = ParsedDocument(
            page_count=12,
            pages=pages,
            native_toc=((1, "Only The Title", 1),),
            content_hash="",
        )

        result = extract_toc(doc)

        assert result.scenario == "A"
        assert result.fallback_only is False
        assert len(result.entries) == 1

    def test_word_outline_stays_authoritative(self) -> None:
        """A Word outline with two headings is structure, not degeneracy."""
        doc = self._doc(((1, "Intro", 1), (1, "Methods", 1)), page_count=4)
        object.__setattr__(doc, "native_toc_is_authoritative", True)

        result = extract_toc(doc)

        assert result.scenario == "A"
        assert len(result.entries) == 2
