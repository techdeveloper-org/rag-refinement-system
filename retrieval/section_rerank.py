"""Section-level reranking for the routing-only API (FR-016).

``POST /v1/route`` is routing-only and must never call the generation LLM, but
``rerank: true`` should still improve section ordering. This module re-orders the
router's candidate sections using **retrieval evidence**: each section's best
chunk relevance inside the routed scope (hybrid dense+BM25 fusion), combined with
the router's own confidence.

    final = (1 - γ) · router_confidence + γ · evidence_score        γ = 0.35

Evidence dominates only where the router was uncertain, so a confident router is
not overridden by a single lucky keyword match. Sections are then re-sorted by
final score (deterministic tie-break on section id), and the returned confidences
are the final scores so the caller sees the post-rerank ordering rationale.

No generation model is involved; only the retrieval index is consulted.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from backend.app.api.interfaces import DependencyUnavailable, Retriever, RoutedSection

_logger = logging.getLogger(__name__)

EVIDENCE_WEIGHT = 0.35
"""Weight of retrieval evidence in the final section score (γ)."""


def rerank_sections(
    retriever: Retriever,
    *,
    tenant_id: str,
    query: str,
    sections: list[RoutedSection],
    doc_ids: list[str],
    evidence_weight: float = EVIDENCE_WEIGHT,
) -> tuple[list[RoutedSection], bool]:
    """Reorder routed sections by combining router confidence with evidence.

    Args:
        retriever: The retrieval collaborator (hybrid dense+lexical).
        tenant_id: Caller tenant (IDOR guard).
        query: The user's query.
        sections: The router's candidates (already scoped and TOC-validated).
        doc_ids: Documents in scope.
        evidence_weight: γ, how much the evidence score can move the ranking.

    Returns:
        ``(sections, applied)`` where ``applied`` is False when no evidence was
        available and the original order/confidences were returned unchanged (so
        callers never report ``rerank_applied`` for a no-op).
    """
    if not sections:
        return sections, False
    section_titles = {section.section_id: section.title for section in sections}
    try:
        passages = retriever.retrieve(
            tenant_id=tenant_id,
            query=query,
            section_ids=[section.section_id for section in sections],
            doc_ids=doc_ids,
            top_k=max(len(sections) * 4, 8),
            rerank=True,
            section_titles=section_titles,
        )
    except DependencyUnavailable:
        _logger.warning(
            "section rerank skipped: retrieval unavailable", exc_info=True
        )
        return sections, False
    except Exception:  # noqa: BLE001 - reranking must never fail routing
        _logger.warning("section rerank skipped: unexpected error", exc_info=True)
        return sections, False

    if not passages:
        return sections, False

    best: dict[str, float] = {}
    for passage in passages:
        current = best.get(passage.section_id, 0.0)
        best[passage.section_id] = max(current, float(passage.score))

    top_evidence = max(best.values()) if best else 0.0
    if top_evidence <= 0.0:
        return sections, False

    rescored: list[RoutedSection] = []
    for section in sections:
        evidence = best.get(section.section_id, 0.0) / top_evidence
        final = (1.0 - evidence_weight) * section.confidence + evidence_weight * evidence
        rescored.append(replace(section, confidence=round(min(final, 1.0), 4)))

    rescored.sort(key=lambda section: (-section.confidence, section.section_id))
    return rescored, True
