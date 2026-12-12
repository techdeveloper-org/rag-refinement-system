"""The question cache must be keyed by the documents it was built from.

``_load_or_build_cases`` derived its cache key from the manifest fingerprint alone but
filled the cache from the *selected split's* document stages. A dev run therefore wrote a
cache containing only dev cases, and the next held-out run read it back, filtered to
held-out documents, and reported a run with **0 cases** while still printing a
``toc_success`` gate - silently turning "no measurement" into "a measurement". That is the
worst failure mode a benchmark can have, so it is pinned here.
"""

from __future__ import annotations

from pathlib import Path

from benchmark.manifest import CorpusManifest
from benchmark.runner import _load_or_build_cases
from benchmark.stages import DocumentStage

PAGES = [
    "1 Overview\nThis report describes the framework used throughout the document and "
    "introduces the terminology applied in every later chapter of the material.",
    "1.1 Scope\nThis chapter defines the first part of the framework and states which "
    "system boundaries are inside the assessment for this report.",
    "2 Results\nThe results confirm the framework applies across the assessed system "
    "boundaries and summarise the measurements collected during the 2019 review in 12 sites.",
]


def _stage(doc_id: str) -> DocumentStage:
    """Return a prepared-document stub with a two-section TOC."""
    stage = DocumentStage(doc_id=doc_id)
    stage.pages = list(PAGES)
    stage.page_count = len(PAGES)
    stage.toc = [
        {"section_id": "s1", "title": "1 Overview", "level": 1, "page_start": 1, "page_end": 2},
        {"section_id": "s2", "title": "2 Results", "level": 1, "page_start": 3, "page_end": 3},
    ]
    return stage


def _cache_files(cache_dir: Path) -> list[Path]:
    """Return the question-cache files written under ``cache_dir``."""
    return sorted((cache_dir.parent / "benchmark").glob("questions-v2-*.json"))


def test_different_document_sets_do_not_share_a_cache(tmp_path: Path) -> None:
    """Dev and held-out runs must not read each other's cached questions."""
    manifest = CorpusManifest.load()
    dev_ids = [entry.id for entry in manifest.entries[:2]]
    held_ids = [entry.id for entry in manifest.entries[2:4]]

    dev_stages = {doc_id: _stage(doc_id) for doc_id in dev_ids}
    dev_cases = _load_or_build_cases(dev_stages, manifest, tmp_path, 8)
    held_stages = {doc_id: _stage(doc_id) for doc_id in held_ids}
    # Same per_doc on purpose: only the document set differs, so a pass here
    # cannot come from the per_doc part of the cache filename.
    held_cases = _load_or_build_cases(held_stages, manifest, tmp_path, 8)

    assert dev_cases, "the fixture produced no cases at all"
    assert {case.doc_id for case in dev_cases} == set(dev_ids)
    assert held_cases, "the second document set produced no cases"
    assert {case.doc_id for case in held_cases} == set(held_ids), (
        "the second run read the first run's cached questions; the cache key must "
        "include the document set"
    )
    assert len(_cache_files(tmp_path)) == 2, "each document set needs its own cache file"


def test_cache_round_trip_returns_the_same_cases(tmp_path: Path) -> None:
    """Re-reading the cache for the same document set is a faithful round trip."""
    manifest = CorpusManifest.load()
    doc_ids = [entry.id for entry in manifest.entries[:2]]
    stages = {doc_id: _stage(doc_id) for doc_id in doc_ids}

    first = _load_or_build_cases(stages, manifest, tmp_path, 8)
    second = _load_or_build_cases(stages, manifest, tmp_path, 8)

    assert [case.case_id for case in first] == [case.case_id for case in second]
    assert [case.question for case in first] == [case.question for case in second]
