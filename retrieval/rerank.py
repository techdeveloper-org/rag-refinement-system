"""Post-retrieval reranking (FR-016).

The default reranker is a deterministic, dependency-free **feature reranker** that
re-scores the fused candidate set on the signals that matter for document QA, then
applies **Maximal Marginal Relevance** (Carbonell & Goldstein, 1998) so the
evidence set is diverse rather than four paraphrases of the same sentence:

    MMR = argmax_{d ∈ R \\ S} [ λ · rel(d, q) − (1 − λ) · max_{s ∈ S} sim(d, s) ]

with ``λ = 0.7`` (relevance-dominant), lexical Jaccard as the redundancy measure.

Feature score (each term normalised into [0, 1] before weighting):

    rel(q, d) = 0.45·fused + 0.25·query_coverage + 0.20·title_match + 0.10·exact_phrase

* ``query_coverage`` — fraction of query content terms present in the passage
  (guards against a high BM25 score from a single rare token).
* ``title_match`` — routing signal: does the passage sit in a section whose title
  shares the query's terms.
* ``exact_phrase`` — the query's longest content n-gram appears verbatim
  (identifiers, amounts, clause numbers).

``CohereReranker`` is provided for FR-016's "optionally apply Cohere Rerank-3"
path; it is used only when ``COHERE_API_KEY`` is configured and degrades to the
feature reranker on any error, so reranking never makes the answer path fail.
"""

from __future__ import annotations

import importlib
import logging
import math
import os
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from retrieval.lexical import tokenize

from backend.app.api.interfaces import RetrievedPassage

_logger = logging.getLogger(__name__)

MMR_LAMBDA = 0.7
"""Relevance vs. diversity trade-off in MMR (relevance-dominant)."""

FEATURE_WEIGHTS: dict[str, float] = {
    "fused": 0.45,
    "coverage": 0.25,
    "title": 0.20,
    "phrase": 0.10,
}
"""Weights of the feature reranker (sum = 1.0)."""


@runtime_checkable
class Reranker(Protocol):
    """Post-retrieval reranking interface (FR-016)."""

    def rerank(
        self,
        query: str,
        passages: Sequence[RetrievedPassage],
        top_k: int,
        *,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Return at most ``top_k`` passages re-ordered by relevance."""
        ...


def _jaccard(left: set[str], right: set[str]) -> float:
    """Jaccard similarity of two token sets.

    Args:
        left: First token set.
        right: Second token set.

    Returns:
        ``|L ∩ R| / |L ∪ R|`` in [0, 1]; 0.0 when either set is empty.
    """
    if not left or not right:
        return 0.0
    union = left | right
    return len(left & right) / len(union)


def _longest_phrase_hit(query_terms: list[str], text_tokens: list[str]) -> float:
    """Return 1.0 when the query's longest content bigram appears verbatim.

    Args:
        query_terms: Tokenised query.
        text_tokens: Tokenised passage.

    Returns:
        1.0 for a verbatim bigram hit, 0.0 otherwise.
    """
    if len(query_terms) < 2:
        return 0.0
    passage_bigrams = set(zip(text_tokens, text_tokens[1:], strict=False))
    query_bigrams = list(zip(query_terms, query_terms[1:], strict=False))
    return 1.0 if any(bigram in passage_bigrams for bigram in query_bigrams) else 0.0


@dataclass(frozen=True)
class _Scored:
    """Internal re-scoring record."""

    passage: RetrievedPassage
    relevance: float
    tokens: set[str]


class FeatureReranker:
    """Deterministic multi-signal reranker with MMR diversification (default)."""

    def __init__(
        self,
        mmr_lambda: float = MMR_LAMBDA,
        weights: dict[str, float] | None = None,
    ) -> None:
        """Initialize the reranker.

        Args:
            mmr_lambda: Relevance weight in MMR (1.0 disables diversification).
            weights: Feature weights; defaults to :data:`FEATURE_WEIGHTS`.
        """
        self._lambda = min(max(mmr_lambda, 0.0), 1.0)
        self._weights = dict(weights or FEATURE_WEIGHTS)

    def _score(
        self,
        query_terms: list[str],
        passage: RetrievedPassage,
        max_fused: float,
        section_titles: dict[str, str] | None,
    ) -> _Scored:
        """Score one passage on the four relevance features.

        Args:
            query_terms: Tokenised query.
            passage: Candidate passage.
            max_fused: Highest fused score in the candidate set (for scaling).
            section_titles: Section id -> title map for the title signal.

        Returns:
            The scored record.
        """
        tokens = set(tokenize(passage.text))
        query_set = set(query_terms)
        coverage = (
            len(query_set & tokens) / len(query_set) if query_set else 0.0
        )
        title = ""
        if section_titles:
            title = section_titles.get(passage.section_id, "")
        title_tokens = set(tokenize(title))
        title_match = (
            len(query_set & title_tokens) / len(query_set) if query_set and title_tokens else 0.0
        )
        fused = (passage.score / max_fused) if max_fused > 0 else 0.0
        phrase = _longest_phrase_hit(query_terms, tokenize(passage.text))
        relevance = (
            self._weights["fused"] * fused
            + self._weights["coverage"] * coverage
            + self._weights["title"] * title_match
            + self._weights["phrase"] * phrase
        )
        return _Scored(passage=passage, relevance=relevance, tokens=tokens)

    def rerank(
        self,
        query: str,
        passages: Sequence[RetrievedPassage],
        top_k: int,
        *,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Rerank and diversify the candidate passages.

        Args:
            query: The user's question.
            passages: Fused candidates (already scoped to the routed sections).
            top_k: Maximum passages to return.
            section_titles: Section id -> title map used by the title signal.

        Returns:
            The selected passages with their scores replaced by the rerank score.
        """
        if not passages or top_k <= 0:
            return []
        query_terms = tokenize(query)
        max_fused = max((passage.score for passage in passages), default=0.0)
        scored = [
            self._score(query_terms, passage, max_fused, section_titles)
            for passage in passages
        ]

        selected: list[_Scored] = []
        remaining = list(scored)
        while remaining and len(selected) < top_k:
            best_index = 0
            best_value = -math.inf
            for index, candidate in enumerate(remaining):
                redundancy = max(
                    (_jaccard(candidate.tokens, chosen.tokens) for chosen in selected),
                    default=0.0,
                )
                value = (
                    self._lambda * candidate.relevance
                    - (1.0 - self._lambda) * redundancy
                )
                if value > best_value:
                    best_value = value
                    best_index = index
            selected.append(remaining.pop(best_index))

        return [
            replace(item.passage, score=round(item.relevance, 6)) for item in selected
        ]


class CohereReranker:
    """Cohere Rerank-3 adapter (FR-016), with automatic local fallback.

    Uses the Cohere rerank API when ``COHERE_API_KEY`` is set. Any failure
    (missing key, network, quota, unexpected response) degrades to the local
    :class:`FeatureReranker`, so enabling reranking can never break answering.
    """

    MODEL = "rerank-v3.5"
    """Cohere rerank model id (Rerank-3 family)."""

    def __init__(
        self,
        fallback: Reranker | None = None,
        api_key: str | None = None,
        model: str = MODEL,
    ) -> None:
        """Initialize the adapter.

        Args:
            fallback: Reranker used when Cohere is unavailable; defaults to
                :class:`FeatureReranker`.
            api_key: Cohere API key; resolved from the environment when omitted.
            model: Cohere model id.
        """
        self._fallback = fallback or FeatureReranker()
        self._api_key = api_key if api_key is not None else os.environ.get("COHERE_API_KEY")
        self._model = model

    def rerank(
        self,
        query: str,
        passages: Sequence[RetrievedPassage],
        top_k: int,
        *,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Rerank with Cohere, falling back to the local reranker on any error.

        Args:
            query: The user's question.
            passages: Fused candidates.
            top_k: Maximum passages to return.
            section_titles: Section id -> title map for the local fallback.

        Returns:
            The reranked passages (never raises).
        """
        if not passages or top_k <= 0:
            return []
        if not self._api_key:
            return self._fallback.rerank(
                query, passages, top_k, section_titles=section_titles
            )
        try:
            # importlib keeps this optional dependency invisible to type checkers:
            # with a direct `import cohere`, mypy flags import-not-found where the
            # package is absent and an unused-ignore where it is present.
            cohere = importlib.import_module("cohere")

            client = cohere.Client(api_key=self._api_key)
            response = client.rerank(
                model=self._model,
                query=query,
                documents=[passage.text for passage in passages],
                top_n=min(top_k, len(passages)),
            )
            results = []
            for item in getattr(response, "results", []) or []:
                index = int(getattr(item, "index", -1))
                if 0 <= index < len(passages):
                    score = float(getattr(item, "relevance_score", 0.0) or 0.0)
                    results.append(replace(passages[index], score=score))
            return results or self._fallback.rerank(
                query, passages, top_k, section_titles=section_titles
            )
        except Exception:  # noqa: BLE001 - reranking must never fail an answer
            _logger.warning(
                "Cohere rerank unavailable; using the local feature reranker.",
                exc_info=True,
            )
            return self._fallback.rerank(
                query, passages, top_k, section_titles=section_titles
            )


def build_reranker(prefer_cohere: bool = True) -> Reranker:
    """Select a reranker from the environment.

    Args:
        prefer_cohere: Use Cohere when ``COHERE_API_KEY`` is configured.

    Returns:
        A :class:`Reranker` implementation.
    """
    if prefer_cohere and os.environ.get("COHERE_API_KEY"):
        return CohereReranker()
    return FeatureReranker()
