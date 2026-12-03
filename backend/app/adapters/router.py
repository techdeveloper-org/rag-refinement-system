"""Router adapter binding the ``router`` package to the backend Router Protocol.

The backend :class:`Router` Protocol takes ``(tenant_id, document_ids, query,
confidence_threshold, max_sections)`` and returns a :class:`RouterDecision`. The
``router`` package exposes ``route(query, doc_id, toc, *, tenant_id, ...)``
returning a serialized ``RouterOutput`` dict keyed by ``relevant_sections``,
``page_ranges``, ``confidence``, ``fallback``, ``routing_time_ms``, ``rationale``.

This adapter is the join the Phase C gate flagged as missing (FIX-C-01). For each
target document it loads the AUTHORITATIVE TOC from the structure store
(tenant-scoped via :class:`DocumentStore`), shapes it into the ``section_id`` +
page-range entries the router expects, and calls ``router.route`` so the router's
TOC-membership filter runs on the live path. Per ADV-006 multi-document routing is
routing-only: when ``document_ids`` has more than one entry the adapter fans out
one ``route`` call per document and merges the selected sections by descending
confidence, stamping each :class:`RoutedSection` with its owning ``document_id``.
The router never invokes the generation LLM.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from backend.app.api.interfaces import (
    DocumentStore,
    RoutedSection,
    RouterDecision,
    SectionRecord,
)

_logger = logging.getLogger(__name__)

RouteCallable = Callable[..., Awaitable[Mapping[str, Any]]]
"""Signature of ``router.route`` (kept injectable for offline tests)."""

SectionScorer = Callable[[str, str, str], Mapping[str, float]]
"""Signature of an evidence scorer: ``(tenant_id, doc_id, query) -> scores``."""

def _subtree_scope(
    sections: Sequence[SectionRecord],
    routed: Sequence[RoutedSection],
) -> list[RoutedSection]:
    """Widen routed sections to the retrieval scope (each section + its children).

    A router that picks a parent heading (``2 Methods``) is answering a question
    about that whole part of the document, but with hierarchical page ranges the
    parent itself owns only its introductory page - the substance lives in its
    subsections (``2.1 Models``, ``2.2 Retriever: DPR``, ...). Retrieval scoped to
    the parent id alone therefore searched one page and missed the evidence on the
    next one. This expands every routed section to the set of following TOC entries
    with a deeper level, stopping at the next entry of the same or a higher level.

    Children inherit their ancestor's confidence (they are in scope because their
    parent was selected, not because they were scored), so the explainability text
    stays truthful and confidence never exceeds the parent's.

    Args:
        sections: The document's sections in TOC order.
        routed: Sections selected by the router (in router order).

    Returns:
        Routed sections followed by their in-scope descendants, in TOC order.
        Returns ``routed`` unchanged when the TOC carries a flat hierarchy.
    """
    if not sections:
        return list(routed)
    by_id = {section.section_id: section for section in routed}
    scope: list[RoutedSection] = []
    open_ancestor: RoutedSection | None = None
    open_ancestor_level = 0
    for record in sections:
        selected = by_id.get(record.section_id)
        if selected is not None:
            open_ancestor = selected
            open_ancestor_level = record.level
            scope.append(selected)
            continue
        if open_ancestor is not None and record.level > open_ancestor_level:
            scope.append(
                RoutedSection(
                    section_id=record.section_id,
                    title=record.title or "",
                    page_start=record.page_start,
                    page_end=record.page_end,
                    confidence=open_ancestor.confidence,
                    document_id=open_ancestor.document_id,
                )
            )
            continue
        open_ancestor = None
        open_ancestor_level = 0
    # Never drop a routed section (defensive: TOC order should already include it).
    present = {section.section_id for section in scope}
    scope.extend(section for section in routed if section.section_id not in present)
    return scope or list(routed)


_EVIDENCE_WEIGHT = 0.55
"""Weight of lexical evidence when fusing with router confidence (FR-013)."""

_EVIDENCE_FLOOR = 0.25
"""Evidence below this fraction of the best section score is treated as noise."""


def _fuse_evidence(
    routed: list[RoutedSection],
    evidence: Mapping[str, float],
    toc_by_id: Mapping[str, Any],
    doc_id: str,
    confidence_threshold: float,
    max_sections: int,
) -> list[RoutedSection]:
    """Fuse router confidences with lexical evidence scores (FR-013).

    For every TOC section the fused confidence is

        max(router_conf, (1 - w) * router_conf + w * evidence_score)

    so evidence can promote a section the router under-scored but can never outvote
    a router that is already confident. Evidence-only sections (no router entry)
    enter with ``w * evidence_score`` and must clear half the threshold - which is
    what recovers sections whose required vocabulary never appears in the TOC
    digest.

    Args:
        routed: The router's selected sections.
        evidence: Section id -> evidence score in [0, 1].
        toc_by_id: Authoritative TOC entries keyed by section id.
        doc_id: Owning document id (stamped on promoted sections).
        confidence_threshold: Inclusion threshold for promoted sections.
        max_sections: Maximum number of sections to return.

    Returns:
        The fused, thresholded, confidence-ordered section list.
    """
    if not evidence:
        return routed
    top_evidence = max(evidence.values()) or 1.0
    minimum = max(confidence_threshold * 0.5, _EVIDENCE_FLOOR * top_evidence)

    fused: dict[str, RoutedSection] = {}
    for section in routed:
        score = float(evidence.get(section.section_id, 0.0))
        if score >= minimum:
            blended = (
                1.0 - _EVIDENCE_WEIGHT
            ) * section.confidence + _EVIDENCE_WEIGHT * score
            confidence = max(section.confidence, blended)
        else:
            confidence = section.confidence
        fused[section.section_id] = RoutedSection(
            section_id=section.section_id,
            title=section.title,
            page_start=section.page_start,
            page_end=section.page_end,
            confidence=round(min(1.0, confidence), 4),
            document_id=section.document_id,
        )

    for section_id, raw_score in evidence.items():
        score = float(raw_score)
        if section_id in fused or score < minimum:
            continue
        entry = toc_by_id.get(section_id)
        if entry is None:
            continue
        promoted = _EVIDENCE_WEIGHT * score
        if promoted < confidence_threshold * 0.5:
            continue
        fused[section_id] = RoutedSection(
            section_id=section_id,
            title=str(getattr(entry, "title", "") or ""),
            page_start=int(getattr(entry, "page_start", 1) or 1),
            page_end=int(getattr(entry, "page_end", 1) or 1),
            confidence=round(min(1.0, promoted), 4),
            document_id=doc_id,
        )

    if not fused:
        return routed
    ordered = sorted(
        fused.values(), key=lambda section: (-section.confidence, section.page_start)
    )
    return ordered[:max_sections]

_NO_DOCUMENT_GROUP = object()
"""Sentinel group key for a section whose owning ``document_id`` is ``None``.

A distinct object identity is used so an unset (``None``) owning document never
collides with a genuinely empty-string ``document_id`` and the two are never
coalesced into a single fairness group (FIX-8).
"""

_NO_DOCUMENT_SORT_KEY = ""
"""Cross-document tiebreak value for the ``None`` owning-document group.

Sections with a ``None`` owning document sort before any real string id under
the deterministic ``(-confidence, document_id, ...)`` ordering; the live routing
path always stamps a real id, so this only orders the hardened helper path.
"""


def _merge_fairly(
    sections: list[RoutedSection], max_sections: int
) -> list[RoutedSection]:
    """Merge per-document routed sections fairly and deterministically (FIX-9).

    Every contributing document is represented before any document receives a
    second slot, then the remaining slots are filled by descending confidence.

    Tie handling depends on whether the tied sections come from the same document:

    * Within a single document, equal-confidence sections keep the exact order
      the router emitted them (the per-document emission index), so single-document
      routing is unchanged and tied sections are never reordered.
    * Across documents, equal-confidence sections are ordered deterministically by
      ``document_id`` and then by the per-document emission index. This ordering
      does not depend on the order of ``document_ids`` in the request, so swapping
      the request's document order yields the same merged output.

    When more contributing documents are present than ``max_sections``, not every
    document can be represented; the highest-confidence representatives (with the
    cross-document tiebreak) fill the available slots.

    A section whose owning ``document_id`` is ``None`` is placed in its own
    fairness group keyed by a distinct sentinel, so it is never merged with a
    section carrying a genuinely empty-string id (FIX-8). The live routing path
    always stamps a non-None id, so this only hardens the helper.

    Args:
        sections: All routed sections across the target documents, in the
            router's emission order.
        max_sections: Maximum number of sections to return.

    Returns:
        The fairly merged, capped section list.
    """
    by_doc: dict[object, list[RoutedSection]] = {}
    emission_index: dict[int, int] = {}
    for section in sections:
        group_key: object = (
            _NO_DOCUMENT_GROUP
            if section.document_id is None
            else section.document_id
        )
        by_doc.setdefault(group_key, []).append(section)

    for grouped in by_doc.values():
        grouped.sort(key=lambda s: -s.confidence)
        for rank, section in enumerate(grouped):
            emission_index[id(section)] = rank

    def _cross_doc_key(section: RoutedSection) -> tuple[float, str, int]:
        """Order tied cross-document sections independent of the request order."""
        doc_sort_key = (
            _NO_DOCUMENT_SORT_KEY
            if section.document_id is None
            else section.document_id
        )
        return (-section.confidence, doc_sort_key, emission_index[id(section)])

    representatives = [grouped[0] for grouped in by_doc.values()]
    remainder = [section for grouped in by_doc.values() for section in grouped[1:]]
    representatives.sort(key=_cross_doc_key)
    remainder.sort(key=_cross_doc_key)
    return (representatives + remainder)[:max_sections]


def _toc_from_sections(sections: Sequence[SectionRecord]) -> list[dict[str, Any]]:
    """Shape structure-store sections into the router's TOC entry list.

    Each entry carries the ``section_id`` (the universal join/filter key) and the
    authoritative page range plus title/level the router prompt uses.

    Args:
        sections: Tenant-scoped section records for one document.

    Returns:
        TOC entries as ``{section_id, title, level, page_start, page_end, summary}``
        dicts. ``summary`` (the deterministic extractive snippet + tf-idf keyword
        tail written at ingest) is what lets the router match vocabulary that only
        appears in a section BODY - without it, "two RAG formulations" can never
        reach the section titled "2 Methods".
    """
    entries: list[dict[str, Any]] = []
    for section in sections:
        entry: dict[str, Any] = {
            "section_id": section.section_id,
            "title": section.title or "",
            "level": section.level,
            "page_start": section.page_start,
            "page_end": section.page_end,
        }
        summary = getattr(section, "summary", None)
        if summary:
            entry["summary"] = summary
        entries.append(entry)
    return entries


def _routed_sections_from_output(
    output: Mapping[str, Any],
    toc_by_id: Mapping[str, SectionRecord],
    doc_id: str,
) -> list[RoutedSection]:
    """Build RoutedSection objects from one router output, joined to the TOC.

    The router returns selected ``relevant_sections`` (ids), ``page_ranges`` and
    ``confidence`` index-aligned. Titles/pages are read back from the authoritative
    TOC by ``section_id`` so the page range is the structure-store authority.

    Args:
        output: One serialized ``RouterOutput`` dict.
        toc_by_id: Lookup from section_id to its authoritative section record.
        doc_id: The document the sections belong to.

    Returns:
        The selected sections as :class:`RoutedSection` (empty on fallback).
    """
    relevant = output.get("relevant_sections") or []
    confidences = output.get("confidence") or []
    if len(relevant) != len(confidences):
        _logger.warning(
            "router output length mismatch for doc %r: relevant_sections=%d confidence=%d;"
            " sections beyond the shorter list will be dropped",
            doc_id,
            len(relevant),
            len(confidences),
        )
    routed: list[RoutedSection] = []
    for index, section_id in enumerate(relevant):
        record = toc_by_id.get(str(section_id))
        if record is None:
            _logger.warning(
                "Router returned section_id=%r not found in TOC for doc %r; dropping",
                section_id,
                doc_id,
            )
            continue
        if index >= len(confidences):
            continue
        confidence = float(confidences[index])
        routed.append(
            RoutedSection(
                section_id=record.section_id,
                title=record.title or "",
                page_start=record.page_start,
                page_end=record.page_end,
                confidence=confidence,
                document_id=doc_id,
            )
        )
    return routed


_EVIDENCE_WEIGHT = 0.55
"""Weight of lexical evidence when fusing with router confidence (FR-013)."""

_EVIDENCE_FLOOR = 0.25
"""Evidence below this fraction of the best section score is treated as noise."""


def _fuse_evidence(
    routed: list[RoutedSection],
    evidence: Mapping[str, float],
    toc_by_id: Mapping[str, Any],
    doc_id: str,
    confidence_threshold: float,
    max_sections: int,
) -> list[RoutedSection]:
    """Fuse router confidences with lexical evidence scores (FR-013).

    For every TOC section the fused confidence is

        max(router_conf, (1 - w) * router_conf + w * evidence_score)

    so evidence can promote a section the router under-scored but can never outvote
    a router that is already confident. Evidence-only sections (no router entry)
    enter with ``w * evidence_score`` and must clear half the threshold - which is
    what recovers sections whose required vocabulary never appears in the TOC
    digest.

    Args:
        routed: The router's selected sections.
        evidence: Section id -> evidence score in [0, 1].
        toc_by_id: Authoritative TOC entries keyed by section id.
        doc_id: Owning document id (stamped on promoted sections).
        confidence_threshold: Inclusion threshold for promoted sections.
        max_sections: Maximum number of sections to return.

    Returns:
        The fused, thresholded, confidence-ordered section list.
    """
    if not evidence:
        return routed
    top_evidence = max(evidence.values()) or 1.0
    minimum = max(confidence_threshold * 0.5, _EVIDENCE_FLOOR * top_evidence)

    fused: dict[str, RoutedSection] = {}
    for section in routed:
        score = float(evidence.get(section.section_id, 0.0))
        confidence = section.confidence
        if score >= minimum:
            blended = (
                1.0 - _EVIDENCE_WEIGHT
            ) * section.confidence + _EVIDENCE_WEIGHT * score
            confidence = max(section.confidence, blended)
        fused[section.section_id] = RoutedSection(
            section_id=section.section_id,
            title=section.title,
            page_start=section.page_start,
            page_end=section.page_end,
            confidence=round(min(1.0, confidence), 4),
            document_id=section.document_id,
        )

    for section_id, raw_score in evidence.items():
        if section_id in fused:
            continue
        entry = toc_by_id.get(section_id)
        if entry is None:
            continue
        promoted = _EVIDENCE_WEIGHT * float(raw_score)
        if promoted < confidence_threshold * 0.5:
            continue
        fused[section_id] = RoutedSection(
            section_id=section_id,
            title=str(getattr(entry, "title", "") or ""),
            page_start=int(getattr(entry, "page_start", 1) or 1),
            page_end=int(getattr(entry, "page_end", 1) or 1),
            confidence=round(min(1.0, promoted), 4),
            document_id=doc_id,
        )

    if not fused:
        return routed
    ordered = sorted(
        fused.values(), key=lambda section: (-section.confidence, section.page_start)
    )
    return ordered[:max_sections]


class RouterModuleAdapter:
    """Adapts ``router.route`` to the backend Router Protocol (FIX-C-01).

    Loads the authoritative, tenant-scoped TOC from the structure store for each
    target document and delegates section selection to the ``router`` package so
    the TOC-membership filter runs on the live ``/v1/route`` and ``/v1/answer``
    paths. Multi-document requests fan out per document (routing-only, ADV-006).
    """

    def __init__(
        self,
        store: DocumentStore,
        route: RouteCallable,
        section_scorer: SectionScorer | None = None,
    ) -> None:
        """Bind the adapter to a document store and the router entrypoint.

        Args:
            store: Tenant-scoped structure store used to load each TOC.
            route: The ``router.route`` coroutine (injected for testability).
            section_scorer: Optional synchronous ``(tenant_id, doc_id, query) ->
                {section_id: score}`` evidence scorer (FR-013). When provided, the
                router's confidences are fused with lexical evidence from the
                document's real chunk text, which recovers sections whose
                vocabulary never appears in the TOC title/summary. It never invokes
                a generation model.
        """
        self._store = store
        self._route = route
        self._section_scorer = section_scorer

    async def _route_one(
        self,
        tenant_id: str,
        doc_id: str,
        query: str,
        confidence_threshold: float,
        max_sections: int,
    ) -> tuple[list[RoutedSection], Mapping[str, Any], list[RoutedSection]]:
        """Route a single document, loading its TOC from the structure store.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: Target document id.
            query: The untrusted user query.
            confidence_threshold: Inclusion threshold for routed sections.
            max_sections: Maximum number of sections to select.

        Returns:
            A tuple of (routed sections, raw router output, retrieval scope) for
            this document. The scope is the routed sections widened to their
            subsections (see :func:`_subtree_scope`).
        """
        sections = await self._store.get_sections(tenant_id, doc_id)
        toc = _toc_from_sections(sections)
        toc_by_id = {section.section_id: section for section in sections}
        output = await self._route(
            query,
            doc_id,
            toc,
            tenant_id=tenant_id,
            confidence_threshold=confidence_threshold,
            max_sections=max_sections,
        )
        routed = _routed_sections_from_output(output, toc_by_id, doc_id)

        # FR-013 evidence fusion: the router ranks on the TOC digest, the evidence
        # scorer ranks on the document's actual chunk text. Fusing them recovers
        # sections whose vocabulary lives only in the body.
        if self._section_scorer is not None and sections:
            try:
                evidence = self._section_scorer(tenant_id, doc_id, query)
            except Exception:  # noqa: BLE001 - evidence is an enhancement only
                _logger.warning(
                    "section evidence scoring failed; using router confidences only",
                    exc_info=True,
                    extra={"doc_id": doc_id},
                )
                evidence = {}
            if evidence:
                routed = _fuse_evidence(
                    routed,
                    evidence,
                    toc_by_id,
                    doc_id,
                    confidence_threshold,
                    max_sections,
                )
        scope = _subtree_scope(sections, routed)
        return routed, output, scope

    async def route(
        self,
        tenant_id: str,
        document_ids: list[str],
        query: str,
        confidence_threshold: float,
        max_sections: int,
    ) -> RouterDecision:
        """Select relevant sections across the target documents (routing-only).

        For a single document this is one ``router.route`` call against its
        authoritative TOC, and the section order is the router's emitted order by
        descending confidence (ties keep the router's emission order, unchanged
        from the pre-fairness behavior). For multiple documents (ADV-006) it fans
        out one call per document and merges the selected sections fairly: every
        contributing document is represented before any document receives a second
        slot, then the remaining slots are filled by descending confidence with an
        emission-order tiebreak, capped at ``max_sections``. When more documents
        contribute than ``max_sections``, not all can be represented. Fallback is
        reported when no document produced a section. The generation LLM is never
        invoked.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            document_ids: One or more target document ids.
            query: The untrusted user query.
            confidence_threshold: Inclusion threshold for routed sections.
            max_sections: Maximum number of sections to return.

        Returns:
            A :class:`RouterDecision` with the merged routed sections.
        """
        raw = await asyncio.gather(
            *[
                self._route_one(
                    tenant_id, doc_id, query, confidence_threshold, max_sections
                )
                for doc_id in document_ids
            ],
            return_exceptions=True,
        )
        errors = [r for r in raw if isinstance(r, BaseException)]
        if errors:
            import logging as _logging
            _route_logger = _logging.getLogger(__name__)
            for exc in errors:
                if isinstance(exc, asyncio.CancelledError):
                    raise exc
            if len(errors) > 1:
                _route_logger.error(
                    "multi-document routing: %d/%d documents failed"
                    "; raising first error, others logged below",
                    len(errors),
                    len(document_ids),
                )
                for i, exc in enumerate(errors[1:], 1):
                    _route_logger.error(
                        "routing error %d/%d: %s", i, len(errors), exc, exc_info=exc
                    )
            raise errors[0]
        results = [r for r in raw if not isinstance(r, BaseException)]
        all_sections: list[RoutedSection] = []
        scope_sections: list[RoutedSection] = []
        seen_scope: set[str] = set()
        total_time_ms = 0
        rationales: list[str] = []
        for routed, output, scope in results:
            all_sections.extend(routed)
            for section in scope:
                if section.section_id in seen_scope:
                    continue
                seen_scope.add(section.section_id)
                scope_sections.append(section)
            total_time_ms += int(output.get("routing_time_ms") or 0)
            rationale = output.get("rationale")
            if rationale:
                rationales.append(str(rationale))

        merged = _merge_fairly(all_sections, max_sections)
        fallback = not merged
        rationale = " ".join(rationales) if rationales else None
        return RouterDecision(
            relevant_sections=merged,
            fallback=fallback,
            routing_time_ms=total_time_ms,
            rationale=rationale,
            scope_sections=scope_sections,
        )
