"""Regression tests for the FR-013 evidence fusion's graceful degradation.

Two measured held-out failure modes drove these:

1. The back-matter demotion could drop the ONLY lexical evidence (every hit on
   an appendix/references title), turning a routable query into a total
   fallback - ``fallback_rate`` doubled and those cases scored recall 0.
2. When the router abstained entirely, the fused scope carried a single
   section, while the API's documented fallback path retrieves the best
   passages across the whole document. recall@3 for abstained queries was
   measured against one lucky section instead of the top evidence the fallback
   search would have used.
"""

from __future__ import annotations

from typing import Any

from backend.app.adapters.router import _fuse_evidence
from backend.app.api.interfaces import RoutedSection


def _section(section_id: str, confidence: float, title: str = "Body") -> RoutedSection:
    return RoutedSection(
        section_id=section_id,
        title=title,
        page_start=1,
        page_end=2,
        confidence=confidence,
        document_id="doc1",
    )


def _toc(*specs: tuple[str, str]) -> dict[str, Any]:
    return {
        section_id: {"section_id": section_id, "title": title, "page_start": 1, "page_end": 2}
        for section_id, title in specs
    }


def test_router_abstaining_scope_carries_top_evidence_sections() -> None:
    """An abstained router gets the top-3 evidence sections, not one."""
    toc = _toc(("sec_aaa111", "3.4 Proof of Theorem 1"), ("sec_bbb222", "Introduction"),
               ("sec_ccc333", "References"), ("sec_ddd444", "Results"))
    evidence = {"sec_ccc333": 1.0, "sec_bbb222": 0.61, "sec_aaa111": 0.43}

    fused = _fuse_evidence([], evidence, toc, "doc1", 0.7, 3)

    ids = [item.section_id for item in fused]
    assert ids == ["sec_ccc333", "sec_bbb222", "sec_aaa111"]


def test_back_matter_demotion_still_protects_body_sections() -> None:
    """With the router confident, generic titles still cannot crowd the scope."""
    toc = _toc(("sec_aaa111", "4. Evaluation"), ("sec_bbb222", "Abstract"),
               ("sec_ccc333", "References"))
    routed = [_section("sec_aaa111", 0.8)]
    # Abstract and References outscore the body section on raw chunk evidence.
    evidence = {"sec_bbb222": 1.0, "sec_ccc333": 0.9, "sec_aaa111": 0.5}

    fused = _fuse_evidence(routed, evidence, toc, "doc1", 0.7, 3)

    # The router's own section keeps the first slot at its original confidence
    # and the demoted promotions cannot outvote it.
    assert fused[0].section_id == "sec_aaa111"
    assert fused[0].confidence == 0.8


def test_rescue_pass_never_drops_the_only_evidence() -> None:
    """All-generic hits still enter the scope when nothing else survives."""
    toc = _toc(("sec_aaa111", "References"), ("sec_bbb222", "Introduction"))
    evidence = {"sec_aaa111": 1.0, "sec_bbb222": 0.9}

    fused = _fuse_evidence([], evidence, toc, "doc1", 0.7, 3)

    assert [item.section_id for item in fused] == ["sec_aaa111", "sec_bbb222"]


def test_rescue_pass_does_not_fire_for_a_confident_router() -> None:
    """A confident router's scope is never topped up with weak evidence."""
    toc = _toc(("sec_aaa111", "4. Evaluation"), ("sec_bbb222", "5. Related Work"),
               ("sec_ccc333", "6. Tail"), ("sec_ddd444", "7. More"))
    routed = [_section("sec_aaa111", 0.9)]
    evidence = {"sec_bbb222": 1.0, "sec_ccc333": 0.5, "sec_ddd444": 0.4}

    fused = _fuse_evidence(routed, evidence, toc, "doc1", 0.7, 3)

    ids = [item.section_id for item in fused]
    assert ids[0] == "sec_aaa111"
    # Only sections clearing the normal promotion floor join the scope.
    assert "sec_ddd444" not in ids
