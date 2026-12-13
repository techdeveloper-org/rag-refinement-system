"""The question-set cache key must change when a document's TOC changes.

The benchmark caches its question set on disk. Ground truth is anchored on section
ids, so if the TOC changes (a new extractor version, or a coarse chapter that now
splits at its numbered clauses) the cached questions point at section ids that no
longer exist - every recall number silently collapses to zero. That is exactly the
failure this test prevents: the key must cover the TOC, not just the manifest.
"""

from __future__ import annotations

from pathlib import Path

from benchmark import runner
from benchmark.manifest import CorpusEntry, CorpusManifest
from benchmark.stages import DocumentStage


def _stage(doc_id: str, sections: list[dict]) -> DocumentStage:
    """Build a stage with a given TOC."""
    stage = DocumentStage(doc_id=doc_id)
    stage.toc = sections
    stage.page_count = 10
    stage.pages = ["page"] * 10
    return stage


def _manifest() -> CorpusManifest:
    """A one-entry manifest."""
    return CorpusManifest(
        path=Path("config/corpus.yaml"),
        entries=[
            CorpusEntry(
                id="doc-a",
                url="https://example.invalid/a.pdf",
                sha256="0" * 64,
                pages=10,
                domain="test",
                licence="public",
                difficulty=(),
            ),
        ],
    )


def _toc(second_page_start: int) -> list[dict]:
    """A two-section TOC whose second section can move."""
    return [
        {"section_id": "sec_a", "title": "A", "level": 1, "page_start": 1, "page_end": 4},
        {
            "section_id": "sec_b",
            "title": "B",
            "level": 1,
            "page_start": second_page_start,
            "page_end": 10,
        },
    ]


def test_fingerprint_is_stable_for_the_same_toc() -> None:
    """The same documents and TOC give the same key (the cache keeps working)."""
    stages = {"doc-a": _stage("doc-a", _toc(5))}
    assert runner._questions_fingerprint(stages, _manifest()) == runner._questions_fingerprint(
        stages, _manifest()
    )


def test_fingerprint_changes_when_the_toc_changes() -> None:
    """A split/extraction change invalidates the cache instead of mis-scoring it."""
    before = {"doc-a": _stage("doc-a", _toc(5))}
    after = {
        "doc-a": _stage(
            "doc-a",
            [
                {"section_id": "sec_a", "title": "A", "level": 1, "page_start": 1, "page_end": 2},
                {"section_id": "sec_b", "title": "B", "level": 2, "page_start": 3, "page_end": 4},
                {"section_id": "sec_c", "title": "C", "level": 2, "page_start": 5, "page_end": 10},
            ],
        )
    }
    assert runner._questions_fingerprint(before, _manifest()) != runner._questions_fingerprint(
        after, _manifest()
    )


def test_fingerprint_changes_when_a_document_ids_changes() -> None:
    """Adding a document to the split also invalidates the cache."""
    one = {"doc-a": _stage("doc-a", _toc(5))}
    two = {**one, "doc-b": _stage("doc-b", _toc(5))}
    assert runner._questions_fingerprint(one, _manifest()) != runner._questions_fingerprint(
        two, _manifest()
    )
