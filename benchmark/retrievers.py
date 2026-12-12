"""In-process retrieval evidence for the benchmark (no Qdrant required).

``/v1/route`` in production fuses router confidence with *retrieval evidence*
(``backend/app/adapters/router.py::_promote_with_evidence`` and
``retrieval/section_rerank.py``). Measuring only the raw router graph therefore
understates the shipped behaviour.

This module provides a :class:`Retriever`-protocol implementation backed by the
same BM25 index the production lexical path uses
(``retrieval.lexical.BM25Index``), built over section bodies. It is a *stand-in
for the dense+lexical fusion*: ranking quality differs from Qdrant, so any number
measured with it is labelled ``evidence=bm25-in-process`` in the report.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from retrieval.lexical import BM25Index, tokenize

from backend.app.api.interfaces import RetrievedPassage

__all__ = ["SectionEvidenceRetriever"]


@dataclass(frozen=True)
class _Section:
    """A section's searchable representation."""

    section_id: str
    doc_id: str
    title: str
    page_start: int
    text: str


class SectionEvidenceRetriever:
    """BM25 evidence over section bodies, implementing the ``Retriever`` protocol.

    Args:
        sections: ``(section_id, doc_id, title, page_start, text)`` tuples for one
            tenant's corpus.
        title_weight: How many times the title is repeated in the indexed text
            (a crude but effective title boost for BM25).
    """

    def __init__(
        self,
        sections: Iterable[tuple[str, str, str, int, str]],
        *,
        title_weight: int = 3,
    ) -> None:
        self._sections: list[_Section] = []
        chunks: list[dict[str, object]] = []
        for section_id, doc_id, title, page_start, text in sections:
            boosted = " ".join([title] * max(1, title_weight)) + " " + text
            self._sections.append(
                _Section(
                    section_id=section_id,
                    doc_id=doc_id,
                    title=title,
                    page_start=page_start,
                    text=text,
                )
            )
            chunks.append(
                {
                    "chunk_id": section_id,
                    "section_id": section_id,
                    "page": page_start,
                    "text": boosted,
                }
            )
        self._index = BM25Index.from_chunks(chunks) if chunks else None

    def retrieve(
        self,
        *,
        tenant_id: str,
        query: str,
        section_ids: list[str],
        doc_ids: list[str],
        top_k: int = 6,
        rerank: bool = False,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Return the highest-scoring in-scope sections as passages.

        Args:
            tenant_id: Unused (the benchmark runs a single in-memory tenant).
            query: The user query.
            section_ids: Routed section scope.
            doc_ids: Allowed documents.
            top_k: Maximum passages to return.
            rerank: Accepted for protocol compatibility (ordering is already lexical).
            section_titles: Accepted for protocol compatibility.

        Returns:
            Passages ordered by descending BM25 score.
        """
        del tenant_id, rerank, section_titles
        if self._index is None or not section_ids:
            return []
        wanted_sections = set(section_ids)
        wanted_docs = set(doc_ids)
        by_id = {section.section_id: section for section in self._sections}
        hits = self._index.score(tokenize(query))
        passages: list[RetrievedPassage] = []
        for hit in hits:
            section = by_id.get(hit.chunk_id)
            if section is None or section.section_id not in wanted_sections:
                continue
            if wanted_docs and section.doc_id not in wanted_docs:
                continue
            passages.append(
                RetrievedPassage(
                    chunk_id=section.section_id,
                    section_id=section.section_id,
                    doc_id=section.doc_id,
                    page=section.page_start,
                    text=section.text[:2000],
                    score=float(hit.score),
                )
            )
            if len(passages) >= top_k:
                break
        return passages
