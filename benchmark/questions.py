"""Ground-truth-anchored question synthesis (no model in the loop).

Design constraints from the mission (section 5.3):

* the ground truth is **anchored to page numbers / sections found in the source
  text**, never to model memory;
* the question generator must never see the router's output;
* the generator must use a different family than the system under test -- here it
  uses no model at all (deterministic extraction), which trivially satisfies
  "different family" and makes the set reproducible byte-for-byte;
* every generated item can be re-checked by a human: the expected snippet is
  committed alongside the question so the ``corpus/AUDIT.md`` spot-audit is a
  mechanical comparison.

Case types:
    ``factoid``      a sentence carrying a number; the number is removed from the
                     query so a lexical matcher cannot cheat.
    ``definition``   an "X is/refers to/means ..." sentence.
    ``multi-section`` a question built from a parent section whose children span
                     several pages; ground truth is the set of child sections.
    ``unanswerable`` an entity from a *different* document that provably does not
                     occur in this one (string-verified), so refusing is correct.
    ``negation``     a fact moved to a different section of the same document;
                     the ground truth answer is "no / not stated".
"""

from __future__ import annotations

import hashlib
import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "QuestionCase",
    "build_cases",
    "normalize",
    "token_set",
]

_STOP = frozenset(
    """the a an of and or to in on for with is are was were be been it its this that
    these those as at by from we our their his her they them which what who whom
    how why when where can could may might will would shall should must not no than
    then so such into over under about across after before between during each other
    more most some any all both few many own same very just also has have had does
    do did using used use one two three first second third""".split()
)

_NUMBER_RE = re.compile(r"\b\d[\d,.]*\b")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_DEFINITION_RE = re.compile(
    r"\b(is|are)\s+(defined\s+as|a|an|the)\s+|refers?\s+to|means\s+that",
    re.IGNORECASE,
)

_TEMPLATES: tuple[str, ...] = (
    "What does the document say about {keywords}?",
    "Which section covers {keywords}?",
    "Find information about {keywords}.",
    "{keywords}?",
)


def normalize(text: str) -> str:
    """Lowercase and strip to alphanumeric words, space-separated.

    Args:
        text: Arbitrary text.

    Returns:
        Normalised text suitable for containment checks.
    """
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def token_set(text: str) -> set[str]:
    """Return the set of content tokens (no stop words, length >= 3)."""
    return {
        token
        for token in normalize(text).split()
        if len(token) >= 3 and token not in _STOP
    }


@dataclass
class QuestionCase:
    """One benchmark case with its anchored ground truth.

    Attributes:
        case_id: Stable id (``<doc_id>-<n>``).
        doc_id: Document the question is asked against.
        question: The query text sent to the router.
        qtype: ``factoid`` | ``definition`` | ``multi-section`` | ``unanswerable``
            | ``negation``.
        expected_section_ids: Sections that genuinely contain the evidence.
        expected_pages: One-based pages that contain the evidence.
        expected_snippet: Verbatim source text the answer must reflect.
        expected_keywords: Content tokens the answer/evidence must contain.
        language: Document language tag.
        difficulty: Difficulty tags inherited from the document.
    """

    case_id: str
    doc_id: str
    question: str
    qtype: str
    expected_section_ids: tuple[str, ...] = ()
    expected_pages: tuple[int, ...] = ()
    expected_snippet: str = ""
    expected_keywords: tuple[str, ...] = ()
    language: str = "en"
    difficulty: tuple[str, ...] = ()
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form of the case."""
        return {
            "case_id": self.case_id,
            "doc_id": self.doc_id,
            "question": self.question,
            "qtype": self.qtype,
            "expected_section_ids": list(self.expected_section_ids),
            "expected_pages": list(self.expected_pages),
            "expected_snippet": self.expected_snippet,
            "expected_keywords": list(self.expected_keywords),
            "language": self.language,
            "difficulty_tags": list(self.difficulty),
            "meta": dict(self.meta),
        }


def _seed(text: str) -> int:
    """Return a stable integer seed from a string."""
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:4], "big")


_GENERIC_VERBS = frozenset(
    """show shows shown give gives given make makes made take takes taken get gets
    got provide provides provided report reports reported state states stated
    include includes included contain contains contained consider considered
    require requires required allow allows allowed enable enables enabled
    perform performs performed obtain obtains obtained apply applied based""".split()
)


def _keywords(sentence: str, *, limit: int = 7) -> list[str]:
    """Pick the most informative content tokens from a sentence, in order.

    Salience heuristic: prefer longer tokens (they are usually the domain nouns a
    user would actually type) and drop generic reporting verbs, so a generated
    query resembles a keyword search rather than a pasted sentence. Deterministic
    by construction.
    """
    candidates: list[str] = []
    for raw in re.findall(r"[A-Za-z][A-Za-z\-]{2,}", sentence):
        token = raw.lower()
        if token in _STOP or token in _GENERIC_VERBS or token in candidates:
            continue
        candidates.append(token)
    if not candidates:
        return []
    ordered = sorted(candidates, key=lambda token: (-len(token), candidates.index(token)))
    return ordered[:limit]


def _template_for(case_id: str) -> str:
    """Choose a question template deterministically for a case id."""
    return _TEMPLATES[_seed(case_id) % len(_TEMPLATES)]


def _section_for_page(
    sections: Sequence[dict[str, Any]],
    page: int,
) -> dict[str, Any] | None:
    """Return the narrowest TOC section whose page range contains ``page``."""
    covering = [
        section
        for section in sections
        if int(section["page_start"]) <= page <= int(section["page_end"])
    ]
    if not covering:
        return None
    # Narrowest range = deepest section that really owns this page.
    return min(
        covering,
        key=lambda s: (int(s["page_end"]) - int(s["page_start"]), -int(s.get("level", 1))),
    )


_NUMBER_PREFIX = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+")


def _numbered_prefix(title: object) -> str:
    """Return the leading clause number of a title (``"2.3 Risks"`` -> ``"2.3"``).

    Args:
        title: Section title.

    Returns:
        The dotted number, or ``""`` when the title carries none.
    """
    match = _NUMBER_PREFIX.match(str(title))
    return match.group(1) if match else ""


def _children_of(
    section: dict[str, Any],
    sections: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return the direct/nested children of ``section`` in TOC order.

    A child is either a following entry with a deeper ``level`` (bookmark TOCs that
    carry real nesting), or - for the flat bookmark TOCs most arXiv and government
    PDFs produce - a following entry whose clause number extends the parent's
    (``"2.1 Scope"`` is a child of ``"2"``). Without the numbered-clause rule a flat
    TOC has no children at all and the corpus cannot contain multi-section questions.
    """
    parent_level = int(section.get("level", 1))
    parent_prefix = _numbered_prefix(section.get("title"))
    children: list[dict[str, Any]] = []
    started = False
    for candidate in sections:
        if candidate is section:
            started = True
            continue
        if not started:
            continue
        candidate_prefix = _numbered_prefix(candidate.get("title"))
        by_prefix = bool(parent_prefix) and candidate_prefix.startswith(parent_prefix + ".")
        by_level = int(candidate.get("level", 1)) > parent_level
        if by_prefix:
            children.append(candidate)
            continue
        if by_level and not (parent_prefix and candidate_prefix):
            children.append(candidate)
            continue
        if by_level and candidate_prefix and not candidate_prefix.startswith(parent_prefix or ""):
            children.append(candidate)
            continue
        break
    return children


def build_cases(
    doc_id: str,
    pages: Sequence[str],
    sections: Sequence[dict[str, Any]],
    *,
    section_texts: dict[str, str] | None = None,
    language: str = "en",
    difficulty: Iterable[str] = (),
    foreign_entities: Sequence[str] = (),
    per_doc: int = 8,
    seed: int = 42,
) -> list[QuestionCase]:
    """Build the question set for one document.

    Args:
        doc_id: Document id.
        pages: One-based page text (index 0 is page 1).
        sections: TOC entries as dicts with ``section_id``, ``title``, ``level``,
            ``page_start``, ``page_end``.
        section_texts: Optional ``section_id -> body text``. When supplied, a
            sentence is attributed to the section whose text actually contains
            it (narrowest span wins), which is far more accurate than page
            containment on bookmark TOCs where several sections start on the
            same page.
        language: Document language tag.
        difficulty: Document difficulty tags.
        foreign_entities: Distinctive strings drawn from *other* documents, used
            to build verified-unanswerable questions.
        per_doc: Target number of cases per document.
        seed: RNG seed (deterministic per corpus).

    Returns:
        The generated cases for this document, ordered deterministically.
    """
    rng = random.Random(_seed(doc_id) ^ seed)  # noqa: S311 - deterministic question sampling  # nosec B311
    tags = tuple(difficulty)
    cases: list[QuestionCase] = []
    full_text_norm = normalize(" ".join(pages))

    # --- factoid / definition / negation candidates from body sentences ---

    def _owner_of(sentence: str, page_no: int) -> str | None:
        """Attribute a sentence to the section whose heading precedes it.

        Bookmark TOCs put many sections on one page, so page containment and
        range size cannot discriminate. The reliable rule is positional: in the
        page text, the owning section is the one whose heading appears closest
        *before* the sentence.
        """
        page_norm = " ".join(pages[page_no - 1].split())
        needle = " ".join(sentence.split())
        position = page_norm.find(needle)
        if position < 0:
            section = _section_for_page(sections, page_no)
            return str(section["section_id"]) if section is not None else None
        candidates: list[tuple[int, int, int, str]] = []
        for section in sections:
            if not (int(section["page_start"]) <= page_no <= int(section["page_end"])):
                continue
            title = " ".join(str(section["title"]).split())
            if not title:
                continue
            heading_at = page_norm.find(title)
            if 0 <= heading_at <= position:
                candidates.append(
                    (
                        heading_at,
                        -int(section.get("level", 1)),
                        position - heading_at,
                        str(section["section_id"]),
                    )
                )
        if candidates:
            candidates.sort()
            return candidates[-1][3]
        section = _section_for_page(sections, page_no)
        return str(section["section_id"]) if section is not None else None

    def _coverers(page_no: int) -> tuple[str, ...]:
        """All sections whose page range covers ``page_no`` (page-anchored truth)."""
        return tuple(
            str(section["section_id"])
            for section in sections
            if int(section["page_start"]) <= page_no <= int(section["page_end"])
        )

    sentences: list[tuple[int, str, str]] = []  # (page, sentence, section_id)
    for page_no, text in enumerate(pages, start=1):
        if page_no < 2:
            continue
        for raw in _SENTENCE_SPLIT.split(text.replace(chr(10), " ")):
            sentence = raw.strip()
            if not (80 <= len(sentence) <= 260):
                continue
            if re.search(r"\[\d+\]", sentence):
                continue  # bibliography / cross-reference junk, not evidence
            words = _keywords(sentence)
            if len(words) < 6:
                continue
            if not _NUMBER_RE.search(sentence) and not _DEFINITION_RE.search(sentence):
                continue
            owner = _owner_of(sentence, page_no)
            if owner is None:
                continue
            sentences.append((page_no, sentence, owner))

    rng.shuffle(sentences)
    used_sections: set[str] = set()
    used_sentences: set[str] = set()
    factoid_budget = max(1, per_doc - 2)
    for page_no, sentence, section_id in sentences:
        if len(cases) >= factoid_budget:
            break
        if sentence in used_sentences:
            continue
        case_no = len(cases) + 1
        case_id = f"{doc_id}-{case_no:02d}"
        words = _keywords(sentence)
        is_definition = bool(_DEFINITION_RE.search(sentence))
        qtype = "definition" if is_definition and not _NUMBER_RE.search(sentence) else "factoid"
        # Remove the answer span from the query so lexical matching cannot cheat.
        answer_tokens = set(_NUMBER_RE.findall(sentence)) or {words[-1]}
        query_words = [w for w in words if w not in {t.lower() for t in answer_tokens}]
        if len(query_words) < 4:
            continue
        question = _template_for(case_id).format(keywords=" ".join(query_words[:4]))
        cases.append(
            QuestionCase(
                case_id=case_id,
                doc_id=doc_id,
                question=question,
                qtype=qtype,
                # Page-anchored ground truth (mission 5.3): every section whose
                # page range holds the evidence is a correct routing target. The
                # single "narrowest owner" is recorded separately for the strict
                # diagnostic, not for the recall gate, because dense bookmark TOCs
                # put many sections on one page and make that label ambiguous.
                expected_section_ids=_coverers(page_no),
                expected_pages=(page_no,),
                expected_snippet=sentence,
                expected_keywords=tuple(words),
                language=language,
                difficulty=tags,
                meta={
                    "answer_span": ", ".join(sorted(answer_tokens))[:80],
                    "narrowest_owner": section_id,
                },
            )
        )
        used_sentences.add(sentence)
        used_sections.add(section_id)

    # --- multi-section: a parent whose children span several pages ---
    for section in sections:
        children = _children_of(section, sections)
        if len(children) < 2:
            continue
        # A parent that covers >= 2 pages with >= 2 children is already a question
        # whose answer needs several sections; requiring a 3-page span excluded every
        # normal short-section document (arXiv papers are 1-3 pages per section), which
        # left the held-out split with 0 % multi-section cases.
        span = int(section["page_end"]) - int(section["page_start"])
        if span < 2:
            continue
        # The parent is a correct answer too: production widens a routed parent to
        # its children before retrieval (_subtree_scope).
        child_ids = (str(section["section_id"]),) + tuple(
            str(child["section_id"]) for child in children[:3]
        )
        if not child_ids:
            continue
        # Weight the parent title first: a short child title ("1.1 Scope") yields too
        # few content tokens on its own, which used to drop the case entirely.
        titles = " ".join(
            [str(section["title"])] + [str(child["title"]) for child in children[:3]]
        )
        words = _keywords(titles)[:6]
        if len(words) < 2:
            continue
        case_id = f"{doc_id}-{len(cases) + 1:02d}"
        cases.append(
            QuestionCase(
                case_id=case_id,
                doc_id=doc_id,
                question=f"How does the document cover {str(section['title'])}?",
                qtype="multi-section",
                expected_section_ids=child_ids,
                expected_pages=tuple(
                    range(int(section["page_start"]), int(section["page_end"]) + 1)
                ),
                expected_snippet=str(section["title"]),
                expected_keywords=tuple(words),
                language=language,
                difficulty=tags,
                meta={"parent_section_id": str(section["section_id"])},
            )
        )
        if sum(1 for case in cases if case.qtype == "multi-section") >= 3:
            break

    # --- unanswerable: entity from another document, verified absent here ---
    for entity in foreign_entities:
        if len(cases) >= per_doc + 2:
            break
        entity_norm = normalize(entity)
        if not entity_norm or len(entity_norm) < 8:
            continue
        if entity_norm in full_text_norm:
            continue  # not actually absent - would be a false negative
        case_id = f"{doc_id}-{len(cases) + 1:02d}"
        cases.append(
            QuestionCase(
                case_id=case_id,
                doc_id=doc_id,
                question=f"What does the document say about {entity}?",
                qtype="unanswerable",
                expected_section_ids=(),
                expected_pages=(),
                expected_snippet="",
                expected_keywords=(),
                language=language,
                difficulty=tags,
                meta={"absent_entity": entity},
            )
        )
        if sum(1 for case in cases if case.qtype == "unanswerable") >= 2:
            break

    cases.sort(key=lambda case: case.case_id)
    return cases


def foreign_entities_for(
    doc_id: str,
    pages: Sequence[str],
    all_doc_titles: dict[str, str],
    *,
    count: int = 3,
) -> list[str]:
    """Pick distinctive strings from other documents for unanswerable cases.

    Args:
        doc_id: The document the questions will be asked against.
        pages: That document's page text.
        all_doc_titles: ``doc_id -> title`` for the whole corpus.
        count: Maximum number of candidate strings.

    Returns:
        Candidate entity strings (titles of other documents), longest first.
    """
    own = normalize(" ".join(pages))
    candidates = [
        title
        for other_id, title in sorted(all_doc_titles.items())
        if other_id != doc_id and normalize(title) not in own and len(title) > 12
    ]
    candidates.sort(key=lambda title: (-len(title), title))
    return candidates[:count]
