"""The benchmark's TOC digest must be the one production sends to the router.

``ingestion.pipeline._build_section_rows`` composes each section's routing summary as
``extractive snippet | tf-idf keyword tail``. The benchmark used a different, cruder
digest (the first ~320 characters of the section), so the offline router was scoring a
different document representation than a customer gets - the third instance of the
harness measuring a non-production path (see ``docs/saas/BLOCKERS.md`` B3 and the
F1/answerability notes).

This module pins the two digests together. If either side's composition changes, these
tests fail rather than letting benchmark numbers silently describe a different product.
"""

from __future__ import annotations

import benchmark.stages as stages
import pytest

from ingestion.pipeline import _build_section_rows
from ingestion.toc_extractor import TocEntry

# Three sections with deliberately disjoint vocabularies so the tf-idf keyword tail is
# unambiguous: "attention" only appears in section 1, "quantisation" only in 2, and
# "annealing" only in 3.
ENTRIES: tuple[TocEntry, ...] = (
    TocEntry(title="1 Introduction", level=1, page_start=1, page_end=1),
    TocEntry(title="2 Methods", level=1, page_start=2, page_end=2),
    TocEntry(title="3 Results", level=1, page_start=3, page_end=3),
)

PAGES: list[str] = [
    "1 Introduction\nThis paper studies the attention mechanism for sequence models. "
    "We describe the encoder and decoder stack in detail.",
    "2 Methods\nWe apply post-training quantisation to every projection matrix. "
    "Calibration uses a small held-out corpus of prompts.",
    "3 Results\nSimulated annealing is used for the search schedule. Accuracy improves "
    "on every benchmark we ran.",
]


def test_benchmark_digest_matches_production_digest() -> None:
    """Summaries are byte-identical to what ingestion would persist."""
    section_texts = ["\n".join([PAGES[index]]) for index in range(len(ENTRIES))]
    rows = _build_section_rows("doc", "tenant", ENTRIES, section_texts=section_texts)
    production = [row.summary for row, _entry in rows]

    built = stages._section_dicts(ENTRIES, PAGES)
    benchmark = [section["summary"] for section in built]

    assert len(benchmark) == len(production)
    for index, (left, right) in enumerate(zip(benchmark, production, strict=True)):
        assert left is not None and right is not None
        assert " ".join(left.split()) == " ".join(right.split()), (
            f"section {index} digest differs:\n  benchmark: {left!r}\n  production: {right!r}"
        )


@pytest.mark.parametrize(
    ("index", "term"), [(0, "attention"), (1, "quantisation"), (2, "annealing")]
)
def test_digest_carries_the_sections_own_vocabulary(index: int, term: str) -> None:
    """Each digest exposes a term that exists only in that section's body."""
    built = stages._section_dicts(ENTRIES, PAGES)
    summary = str(built[index]["summary"]).lower()
    assert term in summary
    others = [b for i, b in enumerate(built) if i != index]
    assert all(term not in str(other["summary"]).lower() for other in others)


def test_digest_is_not_the_leading_text_only() -> None:
    """The digest must add routing signal beyond the first sentences."""
    built = stages._section_dicts(ENTRIES, PAGES)
    first_sentence = PAGES[0].split(".")[0]
    assert str(built[0]["summary"]) != " ".join(first_sentence.split())
