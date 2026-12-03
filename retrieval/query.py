"""Query understanding and rewriting (FR-015).

Two deterministic, explainable strategies are implemented:

1. **Normalisation + TOC-vocabulary expansion** (:class:`TocQueryRewriter`)
   — trims noise, and expands acronyms/aliases using vocabulary mined from the
   document's own section titles (``"PTO"`` ↔ ``"paid time off"``). Expansion only
   ever uses terms that exist in the document's structure, so it cannot drift to
   off-topic vocabulary.

2. **Pseudo-relevance feedback** (:func:`pseudo_relevance_expansion`)
   — the Rocchio idea from ``information-retrieval-mastery-core`` §M5 in its
   blind/PRF form: treat the top-k retrieved passages as pseudo-relevant and
   append the ``m`` highest tf-idf terms not already in the query. This recovers
   the document's own phrasing for vague queries ("how do I get reimbursed" →
   adds "expense", "claim", "receipt") without any labelled data.

Both return the expansion terms so routing/answer responses stay interpretable
(NFR-011): the user can see exactly what the query was rewritten to.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from retrieval.lexical import tokenize

_ACRONYM_RE = re.compile(r"([A-Za-z][A-Za-z\- ]{2,60})\s*\(([A-Z]{2,8})\)")
"""Match ``"paid time off (PTO)"`` in titles to mine acronym pairs."""

MAX_EXPANSIONS = 6
"""Maximum expansion terms appended per rewrite."""


@dataclass(frozen=True)
class RewriteResult:
    """Outcome of a query rewrite (kept fully explainable, NFR-011).

    Attributes:
        original: The query as the user typed it.
        normalized: Whitespace/punctuation-normalised query.
        expanded: The query text actually used for retrieval/routing.
        expansions: Terms added, in the order added.
        strategy: Machine-readable strategy name.
    """

    original: str
    normalized: str
    expanded: str
    expansions: tuple[str, ...] = field(default_factory=tuple)
    strategy: str = "none"


def normalize_query(query: str) -> str:
    """Collapse whitespace and strip decorative characters.

    Args:
        query: The raw user query.

    Returns:
        A single-line, whitespace-normalised query.
    """
    collapsed = re.sub(r"\s+", " ", query).strip()
    return collapsed.replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')


class TocQueryRewriter:
    """Acronym/alias expansion mined from the document's own TOC titles."""

    def __init__(self, max_expansions: int = MAX_EXPANSIONS) -> None:
        """Initialize the rewriter.

        Args:
            max_expansions: Maximum terms appended to one query.
        """
        self._max = max_expansions

    @staticmethod
    def _alias_map(toc_titles: Sequence[str]) -> dict[str, str]:
        """Build a bidirectional acronym/alias map from TOC titles.

        Args:
            toc_titles: Section titles of the target document.

        Returns:
            Mapping of a short form to its long form and vice versa.
        """
        aliases: dict[str, str] = {}
        for title in toc_titles:
            for match in _ACRONYM_RE.finditer(title):
                long_form = match.group(1).strip().lower()
                acronym = match.group(2).strip().lower()
                aliases[acronym] = long_form
                aliases[long_form] = acronym
        return aliases

    def rewrite(self, query: str, toc_titles: Sequence[str]) -> RewriteResult:
        """Normalise the query and expand acronyms/aliases from the TOC.

        Args:
            query: The raw user query.
            toc_titles: Section titles of the target document.

        Returns:
            A :class:`RewriteResult` with any expansions applied.
        """
        normalized = normalize_query(query)
        lowered = normalized.lower()
        aliases = self._alias_map(toc_titles)
        expansions: list[str] = []
        for short, long_form in aliases.items():
            if len(expansions) >= self._max:
                break
            if short in lowered and long_form.lower() not in lowered:
                expansions.append(long_form)
        expanded = normalized + (" " + " ".join(expansions) if expansions else "")
        return RewriteResult(
            original=query,
            normalized=normalized,
            expanded=expanded,
            expansions=tuple(expansions),
            strategy="toc_alias" if expansions else "normalize",
        )


def pseudo_relevance_expansion(
    query: str,
    passages: Sequence[str],
    max_terms: int = MAX_EXPANSIONS,
) -> tuple[list[str], list[str]]:
    """Select high-value expansion terms from pseudo-relevant passages (PRF/Rocchio).

    Terms are ranked by tf-idf weight computed over the pseudo-relevant set, so a
    term that recurs across the top passages but is absent from the query wins.

    Args:
        query: The (normalised) query.
        passages: Text of the top-k retrieved passages (pseudo-relevant set).
        max_terms: Maximum number of terms to return.

    Returns:
        A ``(terms, debug_reasons)`` pair; ``debug_reasons`` explains each term as
        ``"term:tf-idf"`` for interpretability.
    """
    query_terms = set(tokenize(query))
    if not passages or max_terms <= 0:
        return [], []
    doc_count = len(passages)
    document_frequency: Counter[str] = Counter()
    term_frequency: Counter[str] = Counter()
    for passage in passages:
        tokens = tokenize(passage)
        document_frequency.update(set(tokens))
        term_frequency.update(tokens)
    scored: list[tuple[float, str]] = []
    for term, frequency in term_frequency.items():
        if term in query_terms or len(term) < 3 or term.isdigit():
            continue
        idf = math.log((doc_count + 1) / (document_frequency.get(term, 0) + 1)) + 1.0
        scored.append((frequency * idf, term))
    scored.sort(key=lambda item: (-item[0], item[1]))
    chosen = [(term, round(score, 4)) for score, term in scored[:max_terms]]
    return [term for term, _ in chosen], [f"{term}:{score}" for term, score in chosen]
