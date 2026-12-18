"""TOC extraction across the three ingestion scenarios (STORY-009, FR-002).

Resolves a document's table of contents into authoritative, contiguous,
non-overlapping page ranges - the section interval map the chunker and router
depend on (toc-dsa-delta, AC-002). Three scenarios are supported:

    * Scenario A - native bookmarks: PyMuPDF ``get_toc()`` yields ``(level,
      title, page)`` triples directly (ADR-4, highest coverage, lowest risk).
    * Scenario B - heuristic headers: when there are no bookmarks, detect headers
      from per-block font size / weight / position, optionally refined by a
      pluggable LLM hook, producing a pseudo-TOC.
    * Scenario C - none detected: neither bookmarks nor confident headers exist;
      the document is returned ``fallback_only=True`` (whole-document RAG path).

Page-end derivation is identical in A and B: a section ends one page before the
next sibling's start, and the last section ends at ``total_pages`` (toc-dsa-delta).
Raw triples are STABLE-sorted by clamped page_start ascending before survivor
selection (ING-A1), so an out-of-order raw TOC (a legitimately earlier-page section
appearing after a later-page one) is reordered rather than dropped; only true
same-start duplicates are dropped. An entry whose computed span would be non-positive
is never emitted, so every resolved range is both disjoint and valid
(``1 <= page_start <= page_end <= total_pages``). The shared page's content is still
chunked under the sibling that actually spans it, so dropping loses no content.

When the page anchors carry no usable structure - more than one distinct raw title
but every entry collapses onto a single surviving start page (ING-A2, e.g. a
mis-paginated PDF whose bookmarks all anchor page 1) - emitting one giant section
would destroy section-level routing granularity and mislead the router. In that
degenerate case the extractor degrades to the no-structure path (Scenario C,
``fallback_only=True``) instead of emitting a single misleading section. TOC entries
are structural metadata (titles + page numbers), never PII.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ingestion.parser import ParsedDocument

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TocEntry:
    """A resolved TOC entry with an authoritative inclusive page range.

    Attributes:
        level: Hierarchy level (1 = top, 2 = sub, ...).
        title: Section heading text (structural metadata, not PII).
        page_start: One-based first page of the section (inclusive).
        page_end: One-based last page of the section (inclusive).
    """

    level: int
    title: str
    page_start: int
    page_end: int


@dataclass(frozen=True)
class TocResult:
    """Outcome of TOC extraction for one document.

    Attributes:
        entries: Resolved TOC entries (empty when ``fallback_only``).
        scenario: One of ``"A"``, ``"B"``, ``"C"`` recording the route taken.
        fallback_only: True when no structure was found (Scenario C); the
            document must use whole-document RAG and persist no sections.
    """

    entries: tuple[TocEntry, ...]
    scenario: str
    fallback_only: bool


@runtime_checkable
class LlmRefiner(Protocol):
    """Injectable LLM-refine hook for Scenario B heuristic headers.

    A refiner receives the candidate heuristic entries and returns a possibly
    improved set (de-noised titles, corrected levels). The interface only is
    specified here; production wiring and tests inject concrete implementations.
    """

    def refine(self, candidates: tuple[TocEntry, ...]) -> tuple[TocEntry, ...]:
        """Refine candidate heuristic TOC entries.

        Args:
            candidates: Heuristically detected entries (page ranges already set).

        Returns:
            A refined tuple of entries; page ranges are re-derived by the caller
            so a refiner need not keep them contiguous.
        """
        ...


_MIN_HEADER_SIZE_RATIO: float = 1.15
"""A block is a header candidate when its font size exceeds the body median by this ratio."""

def _starts_heading_word(ch: str) -> bool:
    """Report whether *ch* can start a heading word in any script.

    Uppercase Latin/Greek/Cyrillic letters qualify, digits qualify, and so do
    letters of caseless scripts (Devanagari, Arabic, Hebrew, CJK, ...): their
    ``isupper()`` is always False, so a plain ``isupper()`` test silently
    rejected every Hindi/Arabic heading in the document.

    Args:
        ch: The first character of a candidate title.

    Returns:
        True when the character may start a heading.
    """
    if ch.isupper() or ch.isdigit():
        return True
    return ch.isalpha() and not ch.islower()


_SECTION_NUMBER_RE: re.Pattern[str] = re.compile(
    r"^(?P<number>\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)(?P<rest>[A-Za-z0-9].*)$"
)
"""Leading section number of a heading: ``3``, ``2.1``, ``A``, ``A.1``."""


def normalize_heading_title(title: str) -> str:
    """Put a space between a heading's section number and its text.

    PDF text runs frequently glue the number to the title because the number and
    the title are separate spans with no intervening space (``3.1Experimental
    Setup``, ``1Introduction``). That single missing space breaks three things at
    once: the title is unreadable in a citation, ``_extractive_summary`` cannot
    find the heading inside its own page text to anchor the summary, and any
    caller matching an expected section name by substring misses.

    The split is conservative: it only fires when the character after the number
    is an upper-case letter (so ``Abstract`` is never split into ``A bstract``,
    and a title such as ``Three Models`` is untouched).

    Args:
        title: Raw heading text.

    Returns:
        The heading with a normalised ``number + space + text`` prefix.
    """
    collapsed = " ".join(str(title).split())
    match = _SECTION_NUMBER_RE.match(collapsed)
    if match is None:
        return collapsed
    rest = match.group("rest")
    if not rest or not _starts_heading_word(rest[0]):
        return collapsed
    # A single LETTER prefix followed by an ALL-CAPS word is a word, not an
    # appendix marker: "MINISTRY OF LAW" must not become "M INISTRY OF LAW", and
    # neither should a drop-capped heading that was already merged. Only a
    # Title-Case continuation ("AAmbiguity" -> "Ambiguity") is a real marker.
    if match.group("number").isalpha() and rest.split()[0].isupper():
        return collapsed
    return f"{match.group('number')} {rest}"


def _select_survivors(
    raw: list[tuple[int, str, int]], bounded_total: int
) -> list[tuple[int, str, int]]:
    """Clamp, stable-sort and de-duplicate raw ``(level, title, start)`` triples.

    Clamping keeps every anchor inside ``1..bounded_total`` and the STABLE sort by
    start preserves author order for entries that share a page, so an out-of-order
    bookmarks list is reordered rather than mangled (ING-A1).

    Sections that share a start page are KEPT. Dropping them (the previous
    behaviour) silently deleted most of a two-column paper's structure: in a
    typical "RAG" style outline, ``2.1``..``2.4`` all anchor page 3 and only
    ``2.1`` survived - 17 of 29 real sections were lost, which is exactly the
    routing recall the product depends on. Shared pages are legal because a
    section's ``page_start <= page_end`` still holds when several headings sit on
    one page; the chunker slices each section's own text out of that page using
    the heading offsets (see ``ingestion.chunker.section_page_texts``).

    Only true duplicates are removed: the same normalised title anchored to the
    same page (a bookmark repeated, or a heading detected twice).

    Args:
        raw: ``(level, title, page_start)`` triples (any order).
        bounded_total: Page count clamped to at least 1.

    Returns:
        Survivor triples, ordered by start page, each start in ``1..bounded_total``.
    """
    clamped = [
        (level, normalize_heading_title(title), max(1, min(page_start, bounded_total)))
        for level, title, page_start in raw
    ]
    ordered = sorted(clamped, key=lambda triple: triple[2])
    survivors: list[tuple[int, str, int]] = []
    seen: set[tuple[str, int]] = set()
    for level, title, start in ordered:
        key = (" ".join(title.lower().split()), start)
        if key in seen:
            continue
        seen.add(key)
        survivors.append((level, title, start))
    return survivors


def _is_degenerate_structure(
    raw: list[tuple[int, str, int]], survivors: list[tuple[int, str, int]]
) -> bool:
    """Report whether the page anchors carry no usable section structure (ING-A2).

    The structure is degenerate when the raw TOC names more than one distinct title
    yet every entry collapses onto a SINGLE start page (e.g. a mis-paginated PDF
    whose bookmarks all anchor page 1). Emitting one section per title that all
    claim the same page would give the router a structure it cannot distinguish, so
    the caller degrades to the no-structure path (Scenario C) instead.

    Several sections legitimately sharing a page inside a document that also has
    distinct start pages is NOT degenerate - that is a normal two-column paper.

    Args:
        raw: The original ``(level, title, page_start)`` triples.
        survivors: The survivor triples from ``_select_survivors``.

    Returns:
        True when every surviving section starts on the same page but the raw TOC
        carried multiple distinct titles, signalling the anchors are useless.
    """
    distinct_titles = {str(title).strip() for _, title, _ in raw}
    distinct_pages = {start for _level, _title, start in survivors}
    return len(distinct_pages) <= 1 and len(distinct_titles) > 1


def _derive_page_ranges(
    raw: list[tuple[int, str, int]],
    total_pages: int,
    *,
    trust_shared_pages: bool = False,
) -> tuple[TocEntry, ...]:
    """Turn ``(level, title, page_start)`` triples into disjoint, valid page ranges.

    Each surviving section ends one page before the next surviving section that
    starts LATER; the final surviving section ends at ``total_pages``
    (toc-dsa-delta). Sections that share a start page therefore share that page
    (``page_start == page_end`` for the earlier sibling) instead of being
    discarded, and every emitted range still satisfies
    ``1 <= page_start <= page_end <= total_pages``.

    Args:
        raw: ``(level, title, page_start)`` triples (any order; reordered internally).
        total_pages: Total page count (used for the last section's end).
        trust_shared_pages: Skip the single-start-page degeneracy rule. Set for
            outlines that come from real document structure (Word headings),
            where many sections on one page is normal and the chunker splits
            them by heading offset.

    Returns:
        Resolved TocEntry tuple with valid, ordered page ranges. Empty when the
        structure is degenerate (ING-A2): more than one distinct raw title yet
        every entry collapses onto a single surviving start page. Emitting one giant
        section would destroy routing granularity, so the caller treats an empty
        result here as the no-structure path (Scenario C).
    """
    bounded_total = max(1, total_pages)
    survivors = _select_survivors(raw, bounded_total)

    if not trust_shared_pages and _is_degenerate_structure(raw, survivors):
        return ()

    # Front matter belongs to the first section. When no bookmark anchors page 1
    # (common: the outline starts at "1 Introduction" on page 2), pages before the
    # first anchor were never chunked, so their text could never be retrieved or
    # cited. Extending the first section back to page 1 keeps every page indexed.
    if survivors:
        first_level, first_title, first_start = survivors[0]
        survivors[0] = (first_level, first_title, 1 if first_start > 1 else first_start)

    starts = [start for _level, _title, start in survivors]
    entries: list[TocEntry] = []
    for index, (level, title, start) in enumerate(survivors):
        later = [value for value in starts[index + 1 :] if value > start]
        page_end = (min(later) - 1) if later else bounded_total
        level_val = level if level else 1
        entries.append(
            TocEntry(
                level=max(1, int(level_val)),
                title=str(title).strip(),
                page_start=start,
                page_end=max(start, page_end),
            )
        )
    return tuple(entries)


def _extract_native(doc: ParsedDocument) -> tuple[TocEntry, ...]:
    """Resolve Scenario A entries from the native bookmark TOC.

    Args:
        doc: Parsed document carrying ``native_toc`` bookmark triples.

    Returns:
        Resolved TocEntry tuple, or empty when there are no bookmarks.
    """
    if not doc.native_toc:
        return ()
    raw = [(level, title, page) for level, title, page in doc.native_toc]
    if getattr(doc, "native_toc_is_authoritative", False):
        # A Word outline names the document's sections explicitly, so the
        # "every anchor on one page" degeneracy rule does not apply: a short
        # document legitimately holds all of its headings on one page, and the
        # chunker slices each section out of it by heading offset.
        return _derive_page_ranges(raw, doc.page_count, trust_shared_pages=True)
    return _derive_page_ranges(raw, doc.page_count)


def _median(values: list[float]) -> float:
    """Return the median of a non-empty list of floats.

    Args:
        values: Numeric values.

    Returns:
        Median value, or 0.0 when the list is empty.
    """
    if not values:
        return 0.0
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


_BOILERPLATE_PREFIXES: tuple[str, ...] = (
    "figure", "table", "algorithm", "arxiv:", "doi", "http://", "https://", "copyright",
    "page ", "abstract)", "keywords",
)
"""Block prefixes that are never section headings (captions, citations, boilerplate)."""

_MAX_HEADING_WORDS = 14
"""Maximum word count for a heading candidate; longer lines are prose, not titles."""

_MAX_HEADING_CHARS = 110
"""Maximum character count for a heading candidate."""

_SENTENCE_ENDINGS: tuple[str, ...] = (".", ",", ";", "!", "-", "—", "/")
"""A heading never ends with these; a line that does is wrapped body text.

``?`` and ``:`` are deliberately NOT in this set: papers legitimately title
sections as questions ("3 How Well Can Language Models Retrieve From Input
Contexts?") and clauses ("Note:"). Rejecting them silently deleted every such
heading and cost routing recall on real documents.
"""

_FOOTER_BAND_RATIO = 0.92
"""Ignore candidate headings below this fraction of the page height (running footers).

This used to be a top-band rule (0.6) intended to reject body prose. In a
two-column paper the next section heading routinely starts in the lower half of
the page, so the rule deleted real headings; the typography checks (bold and at
least body-sized) plus :func:`_looks_like_heading` already reject prose.
"""

_COLUMN_SPLIT_RATIO = 0.45
"""A block starting right of this fraction of the page width is in the right column."""

_FRONT_MATTER_RATIO = 0.18
"""Skip page 1 above this fraction of the page height (document title + author block).

The paper title and author lines are set in bold, larger than body type, and sit at
the very top of page 1 - so they satisfy every heading rule and were being indexed
as sections. They are not structure: the first real heading ("Abstract" or
"1 Introduction") starts below the front matter.
"""

_BOLD_MIN_SIZE_RATIO = 0.95
"""Bold lines may match body size but must be at least this fraction of it."""


_CHAPTER_RE: re.Pattern[str] = re.compile(r"^CHAPTER\s+[IVXLCDM]+$")
"""A gazette/statute chapter marker: ``CHAPTER I``, ``CHAPTER XII``."""

_SCHEDULE_RE: re.Pattern[str] = re.compile(
    r"^(?:FIRST|SECOND|THIRD|FOURTH|FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH|"
    r"ELEVENTH|TWELFTH)\s+SCHEDULE$",
    re.IGNORECASE,
)
"""A statute schedule marker: ``FIRST SCHEDULE`` ... ``TWELFTH SCHEDULE``.

Statutes attach tables and forms as numbered schedules; the schedule title is a
stand-alone all-caps block, which ``_looks_like_heading`` deliberately rejects
as a map/table label. Like ``CHAPTER`` markers, a schedule marker is structure
regardless of typography (prodtest finding F5: the bilingual DPDP Rules lost
every schedule heading and degraded to 4 sections).
"""

_DROP_CAP_RE: re.Pattern[str] = re.compile(r"^([A-Z])\s+([A-Z]{2,}[A-Za-z]*)(?=\s|$)")
"""Drop-cap split: a display initial extracted as its own run (``M INISTRY``)."""

_MARGIN_OFFSET = 15.0
"""Points a block must sit left of the body column to count as a marginal note."""

_RIGHT_MARGIN_WIDTH = 130.0
"""Width of the right margin band (points) scanned for gazette marginal notes."""

_MARGINAL_NOTE_SIZE_RATIO = 0.95
"""Marginal notes are set smaller than body text."""

_MARGINAL_NOTE_MAX_WORDS = 9
"""Marginal notes are short section titles (\"Short title and commencement.\")."""


def _merge_drop_caps(text: str) -> str:
    """Rejoin a drop cap with the rest of its word (``M INISTRY`` -> ``MINISTRY``).

    Gazette and magazine layouts set the first letter of a heading as a large
    display span which the PDF text extractor emits as its own run, separated by a
    space. The result reads ``M INISTRY OF ELECTRONICS`` and ``F IRST SCHEDULE``,
    which pollutes the TOC and breaks title matching for every downstream query.

    The merge is deliberately narrow: it only fires when the second token is
    ALL-CAPS (as headings in that layout are), so a genuine initial such as
    ``A Implementation Details`` is left alone.

    Args:
        text: Raw heading candidate.

    Returns:
        The heading with drop caps rejoined.
    """
    collapsed = " ".join(str(text).split())
    match = _DROP_CAP_RE.match(collapsed)
    if match is None:
        return collapsed
    return match.group(1) + collapsed[match.start(2):]


def _main_column_left(doc: ParsedDocument, body_size: float) -> float:
    """Return the left edge of the body text column (modal x0 of body-sized blocks).

    Args:
        doc: Parsed document.
        body_size: The document's modal body font size.

    Returns:
        The most common left coordinate among body-sized blocks, or 0.0 when the
        document has no body-sized block with a usable position.
    """
    weights: dict[float, int] = {}
    for page in doc.pages:
        for block in page.blocks:
            if not block.text.strip():
                continue
            if abs(block.font_size - body_size) > 0.6:
                continue
            key = round(block.x0)
            weights[key] = weights.get(key, 0) + len(block.text)
    if not weights:
        return 0.0
    return float(max(weights.items(), key=lambda item: item[1])[0])


def _looks_like_marginal_note(text: str) -> bool:
    """Report whether a block is a gazette-style marginal note (a section title).

    Legal and regulatory PDFs (Gazette of India, statutes, standards) print each
    section's title in the outer margin, in smaller type, ending with a period:
    ``Short title and commencement.``, ``Definitions.``, ``Grounds for processing
    personal data.``. Those notes are the only section headings such documents
    have, so without them the TOC is empty and the product falls back to
    whole-document retrieval.

    Args:
        text: Candidate block text.

    Returns:
        True when the text is shaped like a marginal note rather than prose.
    """
    candidate = " ".join(text.split())
    if not candidate or len(candidate) > _MAX_HEADING_CHARS:
        return False
    words = candidate.split()
    if not words or len(words) > _MARGINAL_NOTE_MAX_WORDS:
        return False
    letters = sum(ch.isalpha() for ch in candidate)
    if letters < 0.6 * len(candidate):
        return False
    # Prose ends mid-thought (comma/semicolon) or is a full sentence with a verb
    # clause; a note is a title phrase, optionally terminated with a period.
    if candidate.endswith((",", ";", ":", "-", "—")):
        return False
    if any(ch.isdigit() for ch in candidate):
        return False
    # The same junk that fakes typographic headings fakes marginal notes: map
    # and figure labels ("MEDITERRANEAN SEA", "TUNISIALIBYA", "ALGERIA") are
    # all-caps with no lowercase, and narrow-column table text carries soft
    # hyphens ("Accu\u00admu\u00adlation"). Neither is a section title.
    if "\u00ad" in candidate:
        return False
    letters_only = [ch for ch in candidate if ch.isalpha()]
    if letters_only and all(ch.isupper() for ch in letters_only):
        return False
    return _starts_heading_word(candidate[0]) or candidate[0].isalpha()


def _modal_body_size(doc: ParsedDocument) -> float:
    """Return the document's dominant (modal) body font size.

    The mean/median of all block sizes is skewed by the many small runs inside
    2-column academic PDFs; the mode weighted by text length is the size most of
    the body text is actually set in, which is what a heading must exceed.

    Args:
        doc: The parsed document.

    Returns:
        The modal font size, or 0.0 when the document has no blocks.
    """
    weights: dict[float, int] = {}
    for page in doc.pages:
        for block in page.blocks:
            if not block.text.strip():
                continue
            key = round(block.font_size, 1)
            weights[key] = weights.get(key, 0) + len(block.text)
    if not weights:
        return 0.0
    return max(weights.items(), key=lambda item: item[1])[0]


def _looks_like_heading(text: str) -> bool:
    """Apply the structural rules that separate headings from wrapped prose.

    Args:
        text: Candidate block text.

    Returns:
        True when the text is shaped like a section heading.
    """
    candidate = text.strip()
    if not candidate or len(candidate) > _MAX_HEADING_CHARS:
        return False
    words = candidate.split()
    if not words or len(words) > _MAX_HEADING_WORDS:
        return False
    if candidate.endswith(_SENTENCE_ENDINGS):
        return False
    lowered = candidate.lower()
    if lowered.startswith(_BOILERPLATE_PREFIXES):
        return False
    if "et al" in lowered or re.search(r"\[\d+\]", candidate):
        return False
    # Table rows ("G.110 Total Retrieved Documents", "B.2 3.4 12.1") look like
    # headings typographically but are data, not structure.
    if re.match(r"^[A-Z]\.?\d", candidate):
        return False
    # Map labels, table headers and figure text also masquerade as headings:
    # a soft hyphen inside a word marks narrow-column table text ("Accu\u00admu\u00adlation");
    # and an all-caps title with no lowercase and no digit is a map or figure
    # label ("MEDITERRANEAN SEA", "TUNISIALIBYA", "ALGERIA"), not a section
    # heading. Glued capital runs ("QADistractor") are NOT rejected here: real
    # headings glued by PDF extraction look the same as junk table rows.
    if "\u00ad" in candidate:
        return False
    letters_only = [ch for ch in candidate if ch.isalpha()]
    if (
        letters_only
        and all(ch.isupper() for ch in letters_only)
        and not re.search(r"\d", candidate)
    ):
        return False
    first = candidate[0]
    if not _starts_heading_word(first):
        return False
    # Wrapped prose often starts a heading candidate with a leading bullet or a
    # lowercase continuation; require a reasonable letter ratio (not a table row).
    letters = sum(ch.isalpha() for ch in candidate)
    return letters >= 0.5 * len(candidate)


def _detect_headers(doc: ParsedDocument) -> tuple[TocEntry, ...]:
    """Detect section headings from block typography (Scenario B).

    A block is a heading when **all** of these hold:

    1. it is set meaningfully larger than the modal body size, *or* it is bold and
       at least body-sized;
    2. it sits in the top band of its page (or the page height is unknown);
    3. it is shaped like a heading, not wrapped prose (:func:`_looks_like_heading`):
       short, capitalised, not sentence-terminated, not a caption/citation.

    All qualifying blocks are kept (not just the first per page), de-duplicated by
    normalised title, then collapsed into page ranges. Rule 3 is what stops
    2-column papers from treating random paragraph fragments as sections.

    Args:
        doc: Parsed document with per-block font/size/position features.

    Returns:
        Resolved heuristic TocEntry tuple (page ranges derived), or empty when no
        confident header is found.
    """
    body_size = _modal_body_size(doc)
    if body_size <= 0.0:
        return ()

    # (page, column, y0, level, title) so headings come out in READING order.
    # Sorting by title text (the previous behaviour) put a right-column "3.2
    # Results" before a left-column "3.1 Experimental Setup" because "3.2" sorts
    # before "3.1Experimental" once the space is missing - which then produced
    # inverted page ranges.
    raw: list[tuple[int, int, float, int, str]] = []
    seen: set[str] = set()
    column_left = _main_column_left(doc, body_size)
    for page in doc.pages:
        footer_limit = page.height * _FOOTER_BAND_RATIO if page.height > 0 else None
        front_limit = page.height * _FRONT_MATTER_RATIO if page.height > 0 else None
        column_split = page.width * _COLUMN_SPLIT_RATIO if page.width > 0 else None
        right_margin = (page.width - _RIGHT_MARGIN_WIDTH) if page.width > 0 else None
        for block in page.blocks:
            text = block.text.strip()
            if footer_limit is not None and block.y0 > footer_limit:
                continue
            if page.number == 1 and front_limit is not None and block.y0 < front_limit:
                continue

            # ---- Gazette / statute layout -------------------------------------
            # "CHAPTER II" is a top-level heading regardless of typography.
            compact = " ".join(text.split())
            merged = _merge_drop_caps(compact)
            if _CHAPTER_RE.match(merged):
                title = merged
                key = " ".join(title.lower().split())
                if key not in seen:
                    seen.add(key)
                    raw.append((page.number, 0, block.y0, 1, title))
                continue
            # "FIRST SCHEDULE" ... is likewise structure regardless of typography
            # (all-caps, so the typographic path would reject it as a map label).
            if _SCHEDULE_RE.match(merged):
                title = merged.upper()
                key = " ".join(title.lower().split())
                if key not in seen:
                    seen.add(key)
                    raw.append((page.number, 0, block.y0, 1, title))
                continue

            # A section title printed in the outer margin (smaller type, short
            # title phrase) is the only heading such documents have.
            in_margin = column_left > 0 and (
                block.x0 <= column_left - _MARGIN_OFFSET
                or (right_margin is not None and block.x0 >= right_margin)
            )
            if (
                in_margin
                and block.font_size <= body_size * _MARGINAL_NOTE_SIZE_RATIO
                and _looks_like_marginal_note(compact)
            ):
                title = normalize_heading_title(_merge_drop_caps(compact))
                key = " ".join(title.lower().split())
                if key not in seen:
                    seen.add(key)
                    raw.append((page.number, 0, block.y0, 2, title))
                continue

            # ---- Typographic headings (papers, reports, handbooks) ------------
            if not _looks_like_heading(text):
                continue
            is_large = block.font_size >= body_size * _MIN_HEADER_SIZE_RATIO
            is_bold_body = (
                block.is_bold and block.font_size >= body_size * _BOLD_MIN_SIZE_RATIO
            )
            if not (is_large or is_bold_body):
                continue
            title = normalize_heading_title(_merge_drop_caps(text))
            key = " ".join(title.lower().split())
            if key in seen:
                continue
            seen.add(key)
            column = 1 if column_split is not None and block.x0 > column_split else 0
            level = 1 if block.font_size >= body_size * 1.4 else 2
            raw.append((page.number, column, block.y0, level, title))

    if not raw:
        return ()
    raw.sort(key=lambda item: (item[0], item[1], item[2]))
    triples = [(level, title, page) for page, _column, _y0, level, title in raw]
    return _derive_page_ranges(triples, doc.page_count)


_CLAUSE_START_RE: re.Pattern[str] = re.compile(
    r"(?:^|\n)\s*(\d{1,2})\.\s+([A-Z][^\n]{2,90})"
)
"""A numbered clause start: ``2. Definitions. — (1) In these rules ...``."""

_CLAUSE_TITLE_SPLIT_RE: re.Pattern[str] = re.compile(r"\s*(?:\.\s*[—-]|\.\s|;|:)\s*")
"""Ends a clause title at its first sentence/marker boundary."""

_MIN_CLAUSES = 5
"""Fewer numbered clauses than this is a coincidence (list items, footnotes), not structure."""

_MIN_TYPOGRAPHIC_SECTIONS = 3
"""Only fall back to numbered clauses when typography found (almost) nothing."""


def _numbered_clause_floor(doc: ParsedDocument) -> int:
    """Return the minimum clause count that constitutes real structure.

    The default floor is deliberately strict (5): in a typeset document, four
    coincidental ``1.``-style paragraphs are usually list items, not sections.
    An OCR'd page has NO typography at all (every block carries font_size 0), so
    numbered clauses are the ONLY structure signal available and the strict
    floor would push a well-formed 4-section scanned policy into fallback_only.
    There the floor drops to 3 - three ascending numbered clauses in an OCR
    document are structure, not coincidence.

    Args:
        doc: Parsed document.

    Returns:
        The minimum number of numbered clauses required.
    """
    if all(
        block.font_size == 0 for page in doc.pages for block in page.blocks
    ) and any(page.blocks for page in doc.pages):
        return 3
    return _MIN_CLAUSES


def _detect_numbered_clauses(
    doc: ParsedDocument, min_clauses: int = _MIN_CLAUSES
) -> tuple[TocEntry, ...]:
    """Detect sections in a plain numbered-clause document (rules, statutes, policies).

    Notification-style documents (e.g. the DPDP Rules 2025) have *no* typographic
    headings: the body is one font, one size, one column, and each rule begins
    inline as ``2. Definitions. — (1) In these rules ...``. Typography-based header
    detection therefore returns nothing and the document degrades to
    whole-document retrieval, which defeats the product's core promise on exactly
    the document class compliance teams care about.

    This detector reads the paragraph starts instead: a clause number, a title
    phrase, then a boundary. It only accepts a run that looks like real structure -
    at least :data:`_MIN_CLAUSES` clauses, numbers starting at 1 and never
    decreasing - so a list of footnotes or bullet points cannot masquerade as a TOC.

    Args:
        doc: Parsed document.

    Returns:
        Resolved entries (empty when the document does not look numbered-clause).
    """
    found: list[tuple[int, str, int]] = []
    for page in doc.pages:
        for block in page.blocks:
            for match in _CLAUSE_START_RE.finditer(block.text):
                number = int(match.group(1))
                raw_title = match.group(2).strip()
                parts = _CLAUSE_TITLE_SPLIT_RE.split(raw_title, maxsplit=1)
                title = " ".join(parts[0].split()) if parts else ""
                if not title or len(title.split()) > _MARGINAL_NOTE_MAX_WORDS + 3:
                    continue
                if not _starts_heading_word(title[0]):
                    continue
                if title.endswith((",", ";", ":")):
                    continue
                found.append((number, title, page.number))

    if len(found) < min_clauses:
        return ()
    found.sort(key=lambda item: (item[2], item[0]))
    numbered: list[tuple[int, str, int]] = []
    seen: set[int] = set()
    last = 0
    for number, title, page_no in found:
        if number in seen or number < last - 0:
            continue
        seen.add(number)
        numbered.append((number, title, page_no))
        last = number
    if not numbered or numbered[0][0] != 1:
        return ()
    if any(later[0] <= earlier[0] for earlier, later in zip(numbered, numbered[1:], strict=False)):
        return ()
    # Build the entries directly rather than through ``_derive_page_ranges``: the
    # degeneracy guard there rejects multiple titles sharing one start page, but for
    # a numbered-clause document the CLAUSE NUMBER is the ordering authority - a
    # 3-page notification with 40 clauses on page 1 is perfectly well structured.
    entries: list[TocEntry] = []
    for index, (number, title, page_no) in enumerate(numbered):
        later = [
            later_page for _n, _t, later_page in numbered[index + 1 :] if later_page > page_no
        ]
        page_end = (min(later) - 1) if later else max(page_no, doc.page_count)
        entries.append(
            TocEntry(
                level=1,
                title=f"{number}. {title}",
                page_start=page_no,
                page_end=max(page_no, page_end),
            )
        )
    return tuple(entries)


TOC_SPLIT_ENV = "TOC_SPLIT_COARSE_CLAUSES"
"""Env var that enables splitting coarse TOC entries at numbered clauses (default off).

The switch exists so the change can be measured paired - the same split, the same
code, the split off and on - instead of being assumed to help. It is also the
rollback handle if a customer document turns out to have false clause headings.
"""

_MIN_SPLIT_SPAN_PAGES = 8
"""A coarse entry must span at least this many pages before it is split.

Splitting a 2-page chapter into its one numbered clause makes routing *worse*
(section ids churn, page ranges get thinner) without adding granularity.
"""

_MIN_SPLIT_CLAUSES = 3
"""Numbered clause headings one coarse entry must contain before it is split."""

_CLAUSE_HEADING_RE: re.Pattern[str] = re.compile(
    r"^\s*(?:"
    r"(?P<decimal>\d{1,2}(?:\.\d{1,2}){1,3})"
    r"|(?P<label>Article|ARTICLE|Section|SECTION|Rule|RULE|Regulation|Clause|CLAUSE)\s+"
    r"(?P<labelled>\d{1,3}(?:\.\d{1,3}){0,3}|[IVXLC]{1,6})"
    r"(?:\((?P<sub>[0-9a-z]{1,3})\))?"
    r")[\s.:\u2014\u2013-]+"
    r"(?P<title>[^\n]{2,90})\s*$"
)
"""A numbered clause heading at the start of a line: ``4.2.1 Exposure limits``,
``Article 12 Records``, ``Section 3(b) Review``."""

_SPLIT_MAX_LINE_CHARS = 120
"""Longer lines are body text, not headings."""

_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


@dataclass(frozen=True)
class _ClauseHeading:
    """One numbered clause heading found inside a coarse TOC entry.

    Attributes:
        order: Numeric ordering key (e.g. ``(4, 2, 1)`` or ``(12,)``).
        title: The clause title as printed, number included.
        page: One-based page the heading starts on.
    """

    order: tuple[int, ...]
    title: str
    page: int


def _clause_order(
    labelled: str | None, decimal: str | None
) -> tuple[int, ...]:
    """Return a numeric ordering key for a clause heading.

    Args:
        labelled: The number that followed an ``Article``/``Section`` keyword.
        decimal: A dotted decimal number (``4.2.1``), when the heading used one.

    Returns:
        A tuple of integers; empty when the number is not usable.
    """
    if decimal:
        try:
            return tuple(int(part) for part in decimal.split("."))
        except ValueError:
            return ()
    if labelled:
        if labelled.isdigit():
            return (int(labelled),)
        values = [_ROMAN_VALUES.get(char.upper(), 0) for char in labelled]
        return tuple(values) if values and all(values) else ()
    return ()


def _clause_headings_on_page(
    text: str, page_no: int, previous: _ClauseHeading | None
) -> list[_ClauseHeading]:
    """Return the numbered clause headings found on one page, in reading order.

    Args:
        text: The page's text.
        page_no: One-based page number.
        previous: The last heading accepted before this page (for ordering).

    Returns:
        Accepted headings. Only strictly increasing numbers are accepted, so a
        running header or a cross-reference cannot masquerade as a new clause.
    """
    found: list[_ClauseHeading] = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line or len(line) > _SPLIT_MAX_LINE_CHARS:
            continue
        match = _CLAUSE_HEADING_RE.match(line)
        if match is None:
            continue
        order = _clause_order(match.group("labelled"), match.group("decimal"))
        if not order:
            continue
        title = line
        if not _starts_heading_word(match.group("title")[0]):
            continue
        candidate = _ClauseHeading(order=order, title=title, page=page_no)
        if previous is not None and candidate.order <= previous.order:
            continue
        found.append(candidate)
        break
    return found


def _split_one_entry(
    entry: TocEntry, headings: list[_ClauseHeading]
) -> list[TocEntry] | None:
    """Tile one coarse entry with its clause headings.

    The parent's page span is covered exactly: an optional intro entry holds the
    pages before the first clause, then each clause runs to the page before the
    next one starts. Nothing is dropped, no range overlaps, and no range is empty.

    Args:
        entry: The coarse TOC entry being split.
        headings: Accepted headings inside the entry, ascending, one per page.

    Returns:
        The replacement entries, or None when the split cannot preserve the
        coverage invariants (the caller then keeps the original entry).
    """
    first_page = headings[0].page
    parts: list[TocEntry] = []
    if first_page > entry.page_start:
        parts.append(
            TocEntry(
                level=entry.level,
                title=entry.title,
                page_start=entry.page_start,
                page_end=first_page - 1,
            )
        )
    seen_titles = {part.title for part in parts}
    for index, heading in enumerate(headings):
        page_end = (
            headings[index + 1].page - 1 if index + 1 < len(headings) else entry.page_end
        )
        title = heading.title
        if title in seen_titles:
            title = f"{title} (p. {heading.page})"
        seen_titles.add(title)
        parts.append(
            TocEntry(
                level=entry.level + 1,
                title=title,
                page_start=heading.page,
                page_end=max(heading.page, page_end),
            )
        )
    if not parts or parts[0].page_start != entry.page_start:
        return None
    if parts[-1].page_end != entry.page_end:
        return None
    for current, following in zip(parts, parts[1:], strict=False):
        if current.page_end != following.page_start - 1:
            return None
        if current.page_start > current.page_end:
            return None
    return parts


def toc_split_enabled() -> bool:
    """Return whether coarse TOC entries should be split at numbered clauses.

    Returns:
        True only when ``TOC_SPLIT_COARSE_CLAUSES`` is explicitly enabled.

    The default is **off** because the offline dev measurement of the change was
    flat (-0.004 recall@3, 2 regressions / 0 improvements, McNemar p=0.48): the
    offline router scores by term overlap, where finer sections mostly add similar
    distractors. The change targets a real-model failure mode (wrong section), so
    it ships implemented and switchable and is enabled only once a real-model dev
    measurement supports it (Sprint 4 Step 4b).
    """
    return os.environ.get(TOC_SPLIT_ENV, "0").strip().lower() in {"1", "true", "yes", "on"}


def split_coarse_entries(
    entries: tuple[TocEntry, ...],
    pages: tuple[str, ...] | list[str],
    *,
    min_span_pages: int = _MIN_SPLIT_SPAN_PAGES,
    min_clauses: int = _MIN_SPLIT_CLAUSES,
) -> tuple[TocEntry, ...]:
    """Split coarse chapter-level TOC entries at the numbered clauses inside them.

    A bookmark TOC often stops at chapter level ("Chapter 4", pages 40-95) while the
    body is a statute or a standard that numbers every clause inside it. The router
    then has only one candidate for 55 pages, so it can pick the right *chapter* and
    still cite the wrong *section* - the dominant failure mode in the Sprint-2
    failure taxonomy (A2, 44% of failures).

    This splits such an entry at the clause headings printed in its page text
    (``4.2.1``, ``Article 12``, ``Section 3(b)``), keeping the page ranges
    contiguous, disjoint and exactly covering the original span. It is deliberately
    conservative: an entry that already has children, is short, or contains fewer
    than ``min_clauses`` headings is returned untouched, and if any invariant would
    break, the original entries are returned unchanged.

    Args:
        entries: Resolved TOC entries (Scenario A or B).
        pages: Page text, index 0 is page 1.
        min_span_pages: Minimum span before an entry may be split.
        min_clauses: Minimum number of clause headings required.

    Returns:
        The entries, with coarse ones split.
    """
    if not entries or not pages or not toc_split_enabled():
        return entries
    has_child: set[int] = set()
    for index, entry in enumerate(entries):
        for later in entries[index + 1 :]:
            if entry.page_start < later.page_start <= entry.page_end:
                has_child.add(index)
                break
    page_count = len(pages)
    out: list[TocEntry] = []
    changed = False
    for index, entry in enumerate(entries):
        span = entry.page_end - entry.page_start + 1
        if index in has_child or span < min_span_pages:
            out.append(entry)
            continue
        headings: list[_ClauseHeading] = []
        for page_no in range(max(1, entry.page_start), min(entry.page_end, page_count) + 1):
            found = _clause_headings_on_page(
                pages[page_no - 1], page_no, headings[-1] if headings else None
            )
            headings.extend(found)
        if len(headings) < min_clauses:
            out.append(entry)
            continue
        parts = _split_one_entry(entry, headings)
        if parts is None:
            out.append(entry)
            continue
        logger.info(
            "splitting coarse TOC entry %r (pp. %d-%d) into %d clause sections",
            entry.title,
            entry.page_start,
            entry.page_end,
            len(parts),
        )
        out.extend(parts)
        changed = True
    return tuple(out) if changed else entries


def extract_toc(
    doc: ParsedDocument, llm_refiner: LlmRefiner | None = None
) -> TocResult:
    """Extract a TOC for a parsed document across Scenarios A / B / C.

    Routing:
        1. Native bookmarks present -> Scenario A.
        2. Else heuristic headers (optionally LLM-refined) -> Scenario B.
        3. Else nothing detected -> Scenario C (``fallback_only=True``).

    Args:
        doc: Parsed document.
        llm_refiner: Optional injectable hook applied to Scenario B candidates
            before page ranges are re-derived.

    Returns:
        A TocResult with resolved entries and the chosen scenario.
    """
    page_texts = [page.text for page in doc.pages]
    native = _extract_native(doc)
    # A native TOC is only trusted when it actually carries structure. A
    # multi-page paper whose bookmark list holds a single entry (often just the
    # document title) would otherwise become ONE section spanning every page,
    # which starves the router of any granularity (measured: 3 of 25 held-out
    # documents extracted 1 section for 12-88 pages and failed the TOC gate).
    # Word outlines stay authoritative (``native_toc_is_authoritative``): a short
    # document legitimately holds few headings and the chunker slices by offset.
    native_is_structured = len(native) >= _MIN_TYPOGRAPHIC_SECTIONS or getattr(
        doc, "native_toc_is_authoritative", False
    )
    if native and native_is_structured:
        return TocResult(
            entries=split_coarse_entries(native, page_texts),
            scenario="A",
            fallback_only=False,
        )

    heuristic = _detect_headers(doc)
    if len(heuristic) < _MIN_TYPOGRAPHIC_SECTIONS:
        numbered = _detect_numbered_clauses(doc, min_clauses=_numbered_clause_floor(doc))
        if len(numbered) > len(heuristic):
            heuristic = numbered
    if heuristic:
        if llm_refiner is not None:
            refined = llm_refiner.refine(heuristic)
            if not refined and heuristic:
                logger.warning(
                    "LLM refiner returned empty result for %d heuristic entries - "
                    "falling back to Scenario C. doc_id=%s",
                    len(heuristic),
                    getattr(doc, "doc_id", "unknown"),
                )
            raw = [(e.level, e.title, e.page_start) for e in refined]
            heuristic = _derive_page_ranges(raw, doc.page_count)
        if heuristic:
            return TocResult(
                entries=split_coarse_entries(heuristic, page_texts),
                scenario="B",
                fallback_only=False,
            )

    if native:
        # Degenerate bookmarks (a lone title entry) still beat nothing: keep the
        # single-section structure rather than declaring Scenario C.
        return TocResult(
            entries=split_coarse_entries(native, page_texts),
            scenario="A",
            fallback_only=False,
        )

    return TocResult(entries=(), scenario="C", fallback_only=True)
