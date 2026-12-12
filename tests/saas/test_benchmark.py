"""Golden-set regression tests for the benchmark harness (offline, deterministic).

These run in CI on a small committed fixture, so a change that breaks routing
plumbing (TOC extraction, the router graph, evidence fusion, the extractive
answerer) fails here in seconds instead of only in the manual `make benchmark`
workflow. The statistical machinery is unit-tested separately.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from benchmark.manifest import (
    LICENCE_ALLOWLIST,
    CorpusEntry,
    CorpusManifest,
    ManifestError,
)
from benchmark.metrics import bootstrap_diff, mcnemar, proportion, wilson_interval
from benchmark.questions import build_cases
from benchmark.split import HELDOUT_FRACTION, assign, documents_in

HANDBOOK = Path("e2e/fixtures/employee_handbook.pdf")

# Golden questions with the section each one must route to.
GOLDEN = [
    ("expense reimbursement receipts", "Expense Reimbursement Policy"),
    ("information security and data protection", "Information Security and Data Protection"),
    ("remote work and equipment", "Remote Work and Equipment"),
]


class TestMetrics:
    """Confidence intervals and paired tests must be numerically correct."""

    def test_wilson_interval_contains_point_estimate(self) -> None:
        low, high = wilson_interval(32, 65)
        assert low < 32 / 65 < high
        assert 0.0 <= low < high <= 1.0

    def test_wilson_interval_degenerate_inputs(self) -> None:
        assert wilson_interval(0, 0) == (0.0, 1.0)
        low, high = wilson_interval(0, 10)
        assert low == 0.0 and 0.0 < high < 0.5
        low, high = wilson_interval(10, 10)
        assert low > 0.5 and high == pytest.approx(1.0)

    def test_proportion_formats_counts(self) -> None:
        estimate = proportion(1, 4)
        assert estimate.p == 0.25
        assert estimate.as_dict()["successes"] == 1
        assert "1/4" in str(estimate)

    def test_mcnemar_detects_one_sided_improvement(self) -> None:
        baseline = [False] * 20 + [True] * 5
        candidate = [True] * 20 + [True] * 5
        result = mcnemar(baseline, candidate)
        assert result["b_only"] == 20
        assert result["a_only"] == 0
        assert result["p_value"] < 0.001

    def test_mcnemar_identical_systems_is_not_significant(self) -> None:
        values = [True, False, True, False]
        result = mcnemar(values, values)
        assert result["p_value"] == 1.0

    def test_mcnemar_rejects_unpaired_sequences(self) -> None:
        with pytest.raises(ValueError):
            mcnemar([True], [True, False])

    def test_bootstrap_diff_is_reproducible(self) -> None:
        a = [0.0] * 20
        b = [1.0] * 20
        first = bootstrap_diff(a, b)
        second = bootstrap_diff(a, b)
        assert first == second
        assert first["diff"] == 1.0
        assert first["p_two_sided"] < 0.05


class TestSplit:
    """The split must be frozen by document and never straddle a document."""

    def test_split_is_deterministic(self) -> None:
        ids = [f"doc-{index}" for index in range(50)]
        assert assign(ids) == assign(list(reversed(ids)))

    def test_every_document_lands_in_exactly_one_side(self) -> None:
        ids = [f"doc-{index}" for index in range(50)]
        assignment = assign(ids)
        assert set(assignment) == set(ids)
        assert set(assignment.values()) <= {"dev", "heldout"}

    def test_split_keeps_both_sides_non_empty(self) -> None:
        assert documents_in(assign(["only-one"]), "dev") == ["only-one"]
        assignment = assign([f"d{index}" for index in range(3)])
        assert documents_in(assignment, "dev")
        assert documents_in(assignment, "heldout")

    def test_heldout_fraction_is_the_documented_value(self) -> None:
        assert 0.0 < HELDOUT_FRACTION < 0.5


class TestManifest:
    """Manifest validation is the licence and provenance gate."""

    def _entry(self, **overrides: object) -> CorpusEntry:
        payload = {
            "id": "example-doc",
            "url": "https://example.invalid/doc.pdf",
            "licence": "public-domain-us-gov",
        }
        payload.update(overrides)
        return CorpusEntry.from_dict(payload)

    def test_rejects_non_allowlisted_licence(self) -> None:
        with pytest.raises(ManifestError):
            self._entry(licence="all-rights-reserved").validate()

    def test_rejects_unknown_difficulty_tag(self) -> None:
        with pytest.raises(ManifestError):
            self._entry(difficulty_tags=["made-up"]).validate()

    def test_rejects_short_hash(self) -> None:
        with pytest.raises(ManifestError):
            self._entry(sha256="abc").validate()

    def test_rejects_duplicate_ids(self) -> None:
        manifest = CorpusManifest(entries=[self._entry(), self._entry()], path=Path("x"))
        with pytest.raises(ManifestError):
            manifest.validate()

    def test_repo_manifest_is_valid(self) -> None:
        manifest = CorpusManifest.load(Path("e2e/corpus/manifest.json"))
        assert len(manifest) >= 40
        for entry in manifest.entries:
            assert entry.licence in LICENCE_ALLOWLIST
        # At least half the corpus must be pinned, or a number is not reproducible.
        assert len(manifest.pinned()) >= len(manifest) // 2


class TestQuestionGeneration:
    """Generated cases must be anchored to real text and never leak ground truth."""

    def test_expected_snippet_occurs_on_expected_page(self) -> None:
        pages = [
            "Title page",
            "1 Introduction. The system processes 12 documents per minute in "
            "the reference deployment described here.",
            "2 Results. We measured 98 percent accuracy on the held out set with "
            "the calibrated thresholds enabled.",
        ]
        sections = [
            {
                "section_id": "sec_intro",
                "title": "Introduction",
                "level": 1,
                "page_start": 2,
                "page_end": 2,
            },
            {
                "section_id": "sec_results",
                "title": "Results",
                "level": 1,
                "page_start": 3,
                "page_end": 3,
            },
        ]
        cases = build_cases("doc", pages, sections, per_doc=4)
        answerable = [case for case in cases if case.qtype != "unanswerable"]
        assert answerable
        for case in answerable:
            page_text = " ".join(pages[case.expected_pages[0] - 1].split())
            assert " ".join(case.expected_snippet.split()) in page_text
            assert case.expected_section_ids

    def test_answer_span_is_not_in_the_question(self) -> None:
        pages = [
            "Title page",
            "1 Budget. The programme spent 4200 crore rupees on irrigation in "
            "the reference year according to the audited statement.",
        ]
        sections = [
            {
                "section_id": "sec_budget",
                "title": "Budget",
                "level": 1,
                "page_start": 2,
                "page_end": 2,
            }
        ]
        cases = build_cases("doc", pages, sections, per_doc=2)
        for case in cases:
            if case.meta.get("answer_span"):
                assert case.meta["answer_span"].split(",")[0] not in case.question

    def test_unanswerable_cases_are_verified_absent(self) -> None:
        pages = ["Title", "1 Body. The reactor uses 30 control rods in total."]
        sections = [
            {
                "section_id": "sec_body",
                "title": "Body",
                "level": 1,
                "page_start": 2,
                "page_end": 2,
            }
        ]
        cases = build_cases(
            "doc",
            pages,
            sections,
            foreign_entities=["quantum chromodynamics lattice gauge"],
            per_doc=3,
        )
        unanswerable = [case for case in cases if case.qtype == "unanswerable"]
        assert unanswerable
        for case in unanswerable:
            entity = case.meta["absent_entity"].lower()
            assert entity.split()[0] not in " ".join(pages).lower()


@pytest.mark.skipif(not HANDBOOK.is_file(), reason="committed handbook fixture missing")
class TestGoldenEndToEnd:
    """The shipped offline path must route three known questions to the right section."""

    def test_toc_and_routing_on_the_handbook(self) -> None:
        from benchmark.stages import (
            fuse_with_evidence,
            generate_answer,
            prepare_document,
            route_case,
        )
        from router.local_llm import HeuristicRouterLLM

        stage = prepare_document("handbook", HANDBOOK)
        assert stage.toc_success
        titles = {section["section_id"]: section["title"] for section in stage.toc}
        llm = HeuristicRouterLLM()

        async def run() -> list[tuple[str, list[str], str]]:
            results = []
            for query, _expected in GOLDEN:
                route = await route_case(stage, query, llm)
                fused = fuse_with_evidence(stage, query, route)
                routed = [item["section_id"] for item in fused]
                answer, _refused = await generate_answer(
                    stage, query, [{"section_id": sid} for sid in routed]
                )
                results.append((query, routed, answer))
            return results

        for query, routed, answer in asyncio.run(run()):
            expected = dict(GOLDEN)[query]
            routed_titles = [titles.get(section_id, "") for section_id in routed]
            assert any(expected in title for title in routed_titles), (
                f"{query!r} routed to {routed_titles}, expected {expected!r}"
            )
            assert answer.strip()
