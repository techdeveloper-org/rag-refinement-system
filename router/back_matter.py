"""Shared front/back-matter classification for routing and evidence fusion.

Both the offline router (:mod:`router.local_llm`) and the evidence fusion in the
routing adapter (:mod:`backend.app.adapters.router`) need the same structural
prior: Abstract / References / Appendix sections restate the whole document, so
they match almost any question lexically and must be demoted - never silently
dropped, because a question about the abstract itself is legitimate.

Keeping the classifier in one module guarantees the router's TOC-digest ranking
and the chunk-evidence fusion apply identical semantics.
"""

from __future__ import annotations

import re

from retrieval.query import tokenize

GENERIC_SECTION_TOKENS = frozenset(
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

GENERIC_SECTION_PENALTY = 0.45
"""Multiplier applied to the rank/promotion score of an entirely generic section."""

APPENDIX_TITLE_RE = re.compile(r"^[A-Z](?:\.\d+)*\s+[A-Za-z]")
"""An appendix heading: a single capital letter (``A``, ``H.2``) then the title."""


def is_generic_title(title: str) -> bool:
    """Report whether a section title consists only of front/back-matter words.

    Args:
        title: Section title (numbers/punctuation ignored).

    Returns:
        True when every content token of the title is a generic section word.
    """
    tokens = [
        token for token in tokenize(title) if not token.isdigit() and len(token) > 1
    ]
    return bool(tokens) and all(token in GENERIC_SECTION_TOKENS for token in tokens)


def is_back_matter_title(title: str) -> bool:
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
    return is_generic_title(collapsed) or bool(APPENDIX_TITLE_RE.match(collapsed))


def query_names_back_matter(
    query_terms: set[str] | frozenset[str] | list[str],
) -> bool:
    """Report whether the query itself asks about front/back matter.

    When the user explicitly names the matter ("what does the abstract say?",
    "summarise the references"), demotion must not apply - the matter section IS
    the answer.

    Args:
        query_terms: Tokenised query terms.

    Returns:
        True when at least one query term names front/back matter.
    """
    return any(term in GENERIC_SECTION_TOKENS for term in query_terms)
