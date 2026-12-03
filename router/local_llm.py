"""Deterministic offline router LLM (no provider credentials required).

``HeuristicRouterLLM`` implements the same :class:`router.llm.RouterLLM` Protocol as
``ClaudeHaikuRouterLLM`` but scores the authoritative TOC locally instead of calling
a hosted model. It exists so the whole routing path - prompt construction, strict
JSON parsing, TOC-membership filtering, confidence thresholding and fallback - can
be exercised end to end with **no API key and no network**, which is what the
local/dev deployment mode (``LLM_PROVIDER=offline``) and the end-to-end
verification harness use.

Scoring model: lexical relevance of the query terms against each section's title
and summary, using an IDF-weighted term overlap with a title boost. The output is
the same strict JSON object the hosted model is instructed to emit
(``{"ranked_sections": [{"section_id", "confidence"}], "rationale": ...}``), so
``router.schema.parse_router_llm_json`` validates it exactly like a model reply and
the graph's TOC-membership filter still runs unchanged.

The implementation never invents a section id: candidates come only from the
``ALLOWED_SECTION_IDS`` allow-list embedded in the prompt.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter

from retrieval.lexical import BM25Index, LexicalDoc, tokenize

_SECTION_ID_RE = re.compile(r'"(sec_[A-Za-z0-9]+)"')
_TOC_BLOCK_RE = re.compile(r"<<TOC>>(.*?)<</TOC>>", re.DOTALL)
_QUERY_BLOCK_RE = re.compile(r"<<QUERY>>(.*?)<</QUERY>>", re.DOTALL)
_ALLOWED_RE = re.compile(r"ALLOWED_SECTION_IDS:\s*\[(.*?)\]", re.DOTALL)
_WORD_RE = re.compile(r"[a-z0-9]{2,}")

_STOPWORDS = frozenset(
    """a an and are as at be by can could do does for from has have how i if in into
    is it its may me must no not of on or our should so than that the their them then
    there these they this those to was we were what when where which who why will with
    would you your""".split()
)

_TITLE_WEIGHT = 2.0
"""Title matches count double: TOC titles are the strongest structural signal."""

_GENERIC_SECTION_TOKENS = frozenset(
    tokenize(
        "abstract introduction background conclusion conclusions discussion "
        "references bibliography acknowledgments acknowledgements appendix "
        "appendices index preface"
    )
)
"""Titles made up ENTIRELY of these words are front/back matter.

They match almost any question because they are long prose sections that restate
the whole paper, so the lexical router used to rank "Abstract" and "1 Introduction"
above the results section that actually answers the question. They are still
ranked (a question about the abstract is legitimate) - just damped.
"""

_GENERIC_SECTION_PENALTY = 0.45
"""Multiplier applied to the rank score of an entirely generic section."""

_TITLE_HIT_BOOST = 0.6
"""Rank-score multiplier bonus for the fraction of query terms in the section TITLE.

A title hit is the strongest structural signal the TOC offers: a query asking about
the "retrieval component" should prefer "2.2 Retriever: DPR" over a long appendix
that merely mentions retrieval. Confidence is left untouched (it stays the
interpretable IDF-coverage number); only the ordering uses this boost.
"""


_APPENDIX_TITLE_RE = re.compile(r"^[A-Z](?:\.\d+)*\s+[A-Za-z]")
"""An appendix heading: a single capital letter (``A``, ``H.2``) then the title."""


def _is_generic_title(title: str) -> bool:
    """Report whether a section title consists only of front/back-matter words.

    Args:
        title: Section title (numbers/punctuation ignored).

    Returns:
        True when every content token of the title is a generic section word.
    """
    tokens = [token for token in _tokenize(title) if not token.isdigit() and len(token) > 1]
    return bool(tokens) and all(token in _GENERIC_SECTION_TOKENS for token in tokens)


def _is_back_matter_title(title: str) -> bool:
    """Report whether a section is front/back matter for ranking purposes.

    Two shapes are demoted: sections whose title is nothing but a generic heading
    word ("Abstract", "References"), and appendix sections ("A Implementation
    Details", "H Retrieval Collapse"). Both are long, repeat the paper's vocabulary,
    and therefore score highly on any lexical measure while rarely being the section
    that answers a question. They stay rankable - just not first.

    Args:
        title: Section title.

    Returns:
        True when the section should be demoted in the ordering.
    """
    collapsed = " ".join(str(title).split())
    return _is_generic_title(collapsed) or bool(_APPENDIX_TITLE_RE.match(collapsed))


_MIN_CONFIDENCE = 0.05
"""Floor applied to a positive lexical score so ranked-but-weak sections stay visible.

Thresholding (0.7 by default) is applied downstream by the router graph, exactly as
it is for the hosted model, so this floor only controls whether a section is ranked
at all - never whether it clears the caller's threshold.
"""


def _tokenize(text: str) -> list[str]:
    """Tokenise with the SAME stemmed tokenizer the retrieval index uses.

    Sharing one tokenizer is what makes lexical routing and BM25 agree: a query
    containing "formulations" and a section summary containing "formulation" must
    collapse to the same term, or routing silently misses the section.

    Args:
        text: Any text (title, summary, or query).

    Returns:
        Stemmed content words with English stopwords removed.
    """
    return tokenize(text)


class HeuristicRouterLLM:
    """Deterministic lexical router implementing the ``RouterLLM`` Protocol.

    Performs exactly one "model call" worth of work per ``complete`` (no network,
    no generation model), returning the strict JSON contract the router expects.
    """

    def __init__(self, min_confidence: float = _MIN_CONFIDENCE) -> None:
        """Initialize the offline router.

        Args:
            min_confidence: Minimum confidence reported for a section that shares
                at least one term with the query.
        """
        self._min_confidence = min_confidence

    def _parse_toc(
        self, messages: list[dict[str, str]]
    ) -> tuple[list[dict[str, object]], list[str], str]:
        """Extract the TOC digest, the allow-list, and the query from the prompt.

        Only the FINAL user turn is parsed. The prompt is few-shot primed, so the
        earlier user turn is a worked example whose TOC, allow-list and query would
        otherwise be mistaken for the live request (it contains unrelated sections
        such as "Warranty Terms").

        Args:
            messages: The Messages-API-style turns built by
                :func:`router.prompts.build_router_messages`.

        Returns:
            A ``(toc_entries, allowed_ids, query)`` triple. ``toc_entries`` is empty
            when the TOC fence is absent or unparseable.
        """
        user_turns = [
            str(message.get("content", ""))
            for message in messages
            if message.get("role") == "user"
        ]
        user_text = user_turns[-1] if user_turns else ""
        toc_entries: list[dict[str, object]] = []
        toc_match = _TOC_BLOCK_RE.search(user_text)
        if toc_match:
            try:
                parsed = json.loads(toc_match.group(1).strip())
            except (json.JSONDecodeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                toc_entries = [entry for entry in parsed if isinstance(entry, dict)]

        allowed_match = _ALLOWED_RE.search(user_text)
        allowed_ids = []
        if allowed_match:
            allowed_ids = _SECTION_ID_RE.findall(allowed_match.group(1))
        if not allowed_ids:
            allowed_ids = [
                str(entry.get("section_id"))
                for entry in toc_entries
                if entry.get("section_id")
            ]

        query_match = _QUERY_BLOCK_RE.search(user_text)
        query = query_match.group(1).strip() if query_match else user_text
        return toc_entries, allowed_ids, query

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Return the routing JSON reply for the given prompt.

        Args:
            system: The router system prompt (unused; kept for Protocol parity).
            messages: The routing message turns.

        Returns:
            A JSON string matching ``router.schema.RawRouterLLMResponse``.
        """
        del system  # the offline scorer reads only the user turn
        toc_entries, allowed_ids, query = self._parse_toc(messages)
        query_terms = _tokenize(query)

        by_id = {
            str(entry.get("section_id")): entry
            for entry in toc_entries
            if entry.get("section_id")
        }
        # Weighted query coverage (the standard "how much of the question does
        # this section explain?" score). IDF is computed ACROSS sections so generic
        # words weigh less; a title hit counts double because TOC titles are the
        # strongest structural signal. Confidence = covered idf mass / total idf
        # mass, which is an absolute, interpretable value in (0, 1] - unlike the
        # previous score/top-score normalisation that always reported 1.0.
        document_frequencies: Counter[str] = Counter()
        section_terms: dict[str, tuple[set[str], set[str]]] = {}
        for entry in toc_entries:
            section_id = str(entry.get("section_id", ""))
            title_terms = set(_tokenize(str(entry.get("title", ""))))
            body_terms = set(
                _tokenize(
                    f"{entry.get('summary', '')} {entry.get('keywords', '')}"
                )
            )
            section_terms[section_id] = (title_terms, body_terms)
            document_frequencies.update(title_terms | body_terms)
        total_sections = max(len(toc_entries), 1)

        def idf(term: str) -> float:
            """Inverse document frequency of a term across TOC entries.

            Args:
                term: A stemmed query/index term.

            Returns:
                ``ln((N + 1) / (df + 1)) + 1``; always positive.
            """
            return (
                math.log((total_sections + 1) / (document_frequencies.get(term, 0) + 1))
                + 1.0
            )

        unique_query_terms = list(dict.fromkeys(query_terms))
        term_weights = {term: idf(term) for term in unique_query_terms}
        total_mass = sum(term_weights.values()) or 1.0

        # Ranking uses BM25 over (title + summary) per section - the standard IR
        # relevance function, so term frequency and document length are handled
        # correctly instead of binary overlap. Confidence stays an absolute,
        # interpretable quantity: the IDF-weighted fraction of query terms the
        # section covers, with title hits counting double. Ranking and confidence
        # are therefore complementary (BM25 orders, coverage explains).
        lexical_docs = [
            LexicalDoc(
                chunk_id=section_id,
                section_id=section_id,
                page=int(by_id.get(section_id, {}).get("page_start", 0) or 0),
                text=(
                    f"{by_id.get(section_id, {}).get('title', '')} "
                    f"{by_id.get(section_id, {}).get('title', '')} "  # title boost
                    f"{by_id.get(section_id, {}).get('summary', '')}"
                ),
                term_frequencies=dict(
                    Counter(
                        _tokenize(
                            f"{by_id.get(section_id, {}).get('title', '')} "
                            f"{by_id.get(section_id, {}).get('title', '')} "
                            f"{by_id.get(section_id, {}).get('summary', '')}"
                        )
                    )
                ),
                length=len(
                    _tokenize(
                        f"{by_id.get(section_id, {}).get('title', '')} "
                        f"{by_id.get(section_id, {}).get('title', '')} "
                        f"{by_id.get(section_id, {}).get('summary', '')}"
                    )
                ),
            )
            for section_id in allowed_ids
        ]
        bm25 = BM25Index([doc for doc in lexical_docs if doc.length > 0])
        bm25_scores = (
            {hit.chunk_id: hit.score for hit in bm25.score(query_terms)}
            if bm25.size
            else {}
        )

        # A question that explicitly asks about the introduction/conclusion may be
        # answered by those sections; otherwise front/back matter is demoted.
        asked_about_generic = any(
            term in _GENERIC_SECTION_TOKENS for term in unique_query_terms
        )

        scored: list[tuple[float, float, str, int, int]] = []
        for section_id in allowed_ids:
            title_terms, body_terms = section_terms.get(section_id, (set(), set()))
            coverage = 0.0
            for term in unique_query_terms:
                if term in title_terms:
                    coverage += _TITLE_WEIGHT * term_weights[term]
                elif term in body_terms:
                    coverage += term_weights[term]
            confidence = min(1.0, coverage / total_mass)
            title_hits = [term for term in unique_query_terms if term in title_terms]
            title_ratio = len(title_hits) / len(unique_query_terms) if unique_query_terms else 0.0
            rank_score = bm25_scores.get(section_id, 0.0) + coverage
            rank_score *= 1.0 + _TITLE_HIT_BOOST * title_ratio
            is_generic = _is_back_matter_title(
                str(by_id.get(section_id, {}).get("title", ""))
            ) and not asked_about_generic
            if is_generic:
                # Damp the ORDERING score and the reported confidence together: the
                # graph's threshold gate reads confidence, so damping only the rank
                # still let "Abstract" (0.71) clear the 0.7 gate and push the results
                # section out of the retrieval scope entirely.
                rank_score *= _GENERIC_SECTION_PENALTY
                confidence *= _GENERIC_SECTION_PENALTY
            if confidence > 0.0 or rank_score > 0.0:
                scored.append(
                    (
                        rank_score,
                        confidence,
                        section_id,
                        1 if title_hits else 0,
                        0 if is_generic else 1,
                    )
                )

        if not scored:
            return json.dumps(
                {
                    "ranked_sections": [],
                    "rationale": (
                        "Offline lexical router found no shared terms between the "
                        "query and any section title or summary; deferring to "
                        "full-document retrieval (fallback)."
                    ),
                }
            )

        ranked = [
            {
                "section_id": section_id,
                "confidence": round(
                    max(self._min_confidence, confidence),
                    4,
                ),
            }
            # Ordering: (1) sections whose TITLE names a query term, (2) sections
            # that are not front/back matter, (3) lexical score. A title hit is the
            # strongest structural signal available to a TOC-only router, so it is a
            # bucket rather than a bonus - otherwise an appendix that merely repeats
            # the query words in its summary outranks the section that names them.
            for _rank_score, confidence, section_id, _titled, _specific in sorted(
                scored, key=lambda item: (-item[3], -item[4], -item[0], item[2])
            )
        ]

        top_section_id = str(ranked[0]["section_id"])
        top_entry = by_id.get(top_section_id, {})
        top_text = f"{top_entry.get('title', '')} {top_entry.get('summary', '')}"
        matched_terms = sorted(set(query_terms) & set(_tokenize(top_text)))
        top_title = str(top_entry.get("title", top_section_id))
        rationale = (
            f"Offline lexical router ranked {len(ranked)} section(s) by IDF-weighted "
            f"term overlap with the query; strongest match '{top_title}' shared "
            f"term(s): {', '.join(matched_terms) if matched_terms else 'none'}."
        )
        return json.dumps(
            {"ranked_sections": ranked, "rationale": rationale[:2000]}
        )
