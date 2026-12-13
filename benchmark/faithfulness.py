"""Faithfulness and citation precision, measured rather than asserted.

The product promises that every claim in an answer is supported by the cited
section text. Nothing in the harness measured that before Sprint 3
(``SPRINT2_REPORT.md``: "faithfulness NOT MEASURED"), so the promise was untested.

Two levels, the same as in the literature and in the sprint brief:

1. **String overlap (always on, deterministic, no model).** An answer is split into
   claims. A claim is *supported* when the section it cites contains the claim's
   content terms; all numeric tokens of the claim must appear too, because a wrong
   figure is exactly the failure that matters in a numeric document. A claim with
   no citation is attributed to the whole routed context and counted as
   ``uncited``.
2. **Model judge (only when a real provider is configured).** The judge is asked,
   per claim and cited passage, whether the passage supports the claim. It never
   runs offline: an offline "judge" would be the same string check wearing a hat,
   and reporting it as a judge score would be dishonest.

Definitions, fixed here so the report cannot redefine them later:

* ``faithfulness`` = supported claims / all claims (answers that refuse are
  excluded: a refusal asserts nothing).
* ``citation_precision`` = citations that name a routed section whose text
  supports the claim they are attached to / all citations.
* ``citations_unrouted`` = citation brackets that name no section the router
  actually sent. A model citing a section it was never given is citing from memory,
  which is a different (and worse) failure than not citing, so the two are counted
  separately.

Usage::

    from benchmark.faithfulness import measure_faithfulness

    result = measure_faithfulness(answer, routed_sections)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "ClaimCheck",
    "FaithfulnessResult",
    "claim_passages",
    "claim_supported_by_text",
    "content_tokens",
    "measure_faithfulness",
    "parse_citations",
    "split_claims",
]

_TOKEN_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SENTENCE_RE = re.compile(r"(?<=[.!?।॥。！？؟])\s+")
_CLAIM_BOUNDARY_RE = re.compile(
    r"(?<=[.!?।॥。！？؟])[\"'”’)\]]*\s+|(?<=\])[\"'”’)]*\s+(?=[\"“'])"
)
"""Claim boundaries: a sentence end, or the start of a new quotation after a
citation bracket.

The second alternative exists because the offline answerer quotes whole evidence
sentences and some of them have no terminal full stop (they end in a formula or a
number, e.g. "...scaling factor of 1/sqrt(d_k)"). Without it, two cited quotes
merge into one claim carrying two citations, and citation precision then demands
that BOTH cited sections support the merged text.
"""
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")
# A hosted model may cite with ASCII brackets or full-width ones; the Sprint-3
# Groq run produced 「pp. 2-3」-style citations in U+3010/U+3011, which must count
# as citations or every hosted answer would look uncited.
_CITATION_RE = re.compile(r"(?:\[|【)([^\[\]【】]{2,160})(?:\]|】)")
_CITATION_ONLY_RE = re.compile(
    r"^(?:\s*(?:\[[^\[\]【】]{2,160}\]|【[^\[\]【】]{2,160}】))+\s*$"
)
_BRACKET_RE = re.compile(
    r"\[[^\[\]【】]{0,200}\]|【[^\[\]【】]{0,200}】"
)
_NBSP = "\u0001"
"""Non-whitespace placeholder for the spaces inside a citation bracket.

It must not be whitespace: the sentence splitter's space class also matches
U+00A0, so a non-breaking space would still split "pp. 2-3".
"""

_TERMINATORS = ".!?।॥。！？؟"

STOPWORDS: frozenset[str] = frozenset(
    """
    a an the and or but if then than that this these those of in on at to for from by
    with without within into onto over under as is are was were be been being it its
    they them their there here which who whom whose what when where why how all any
    both each few more most other some such no nor not only own same so too very can
    will just should now also does do did done has have had having you your we our us
    i he she his her him one two may must shall about above below after before again
    between during through because while per
    """.split()
)
"""Function words excluded from the content-token overlap."""

BOILERPLATE_SENTENCES: tuple[str, ...] = (
    "based on the routed sections",
    "all statements above are extracted verbatim",
    "try a more specific question",
    "no answer is asserted",
    "no passage text was available",
    "no section met the routing confidence threshold",
    "retrieval therefore did not run",
    "the retrieved passages do not cover enough of the question",
)
"""Sentences that assert no document fact and must not count as claims.

The offline extractive answerer emits these as scaffolding around its quotes.
Counting them as claims would inflate or deflate faithfulness with prose that is
not a factual assertion.
"""


def content_tokens(text: str) -> list[str]:
    """Return the content tokens of ``text`` (lower-cased, stopwords removed).

    Args:
        text: Any text.

    Returns:
        Tokens in order of appearance.
    """
    return [
        token
        for token in (match.group(0).lower() for match in _TOKEN_RE.finditer(text))
        if token not in STOPWORDS and (len(token) > 1 or token.isdigit())
    ]


def _strip_boilerplate(text: str) -> str:
    """Remove the answerer's non-factual scaffolding sentences.

    The offline answerer brackets its quotes with a preamble (ending in ``:``) and
    a footer that has no terminator between it and the citation, so a per-sentence
    filter cannot separate them. Each occurrence is cut from the sentence start to
    the sentence end, ending earlier at a colon when the marker is a preamble.

    Args:
        text: Generated answer text.

    Returns:
        The answer without scaffolding sentences.
    """
    while True:
        lowered = text.lower()
        for marker in BOILERPLATE_SENTENCES:
            index = lowered.find(marker)
            if index == -1:
                continue
            start = max(text.rfind(char, 0, index) for char in _TERMINATORS) + 1
            # A citation bracket often directly follows the full stop that ends the
            # quoted sentence, so the sentence start can land inside the bracket.
            # Never cut a citation in half: resume after its closing bracket.
            bracket_end = text.rfind("]", start, index)
            if bracket_end != -1:
                start = bracket_end + 1
            ends = [pos for pos in (text.find(char, index) for char in _TERMINATORS) if pos != -1]
            end = min(ends) + 1 if ends else len(text)
            colon = text.find(":", index)
            if colon != -1 and colon < end:
                end = colon + 1
            text = text[:start] + " " + text[end:]
            break
        else:
            return text


def split_claims(answer: str) -> list[str]:
    """Split an answer into factual claims.

    A quoted sentence ends with ``."`` or ``.]``, so the closing quote/bracket is
    moved behind the full stop before splitting; otherwise the sentence boundary
    is missed and a quoted claim would be merged into its neighbour.

    Args:
        answer: Generated answer text.

    Returns:
        Sentences that assert something about the document, boilerplate removed.
    """
    # A citation carries its own full stops ("pp. 2-3"), so the spaces inside
    # brackets are hidden while splitting; otherwise one citation becomes three
    # fragments and citation precision silently drops to zero.
    protected = _BRACKET_RE.sub(
        lambda match: match.group(0).replace(" ", _NBSP), _strip_boilerplate(answer)
    )
    merged: list[str] = []
    for raw in _CLAIM_BOUNDARY_RE.split(protected):
        sentence = " ".join(raw.replace(_NBSP, " ").split())
        if not sentence:
            continue
        if merged and _CITATION_ONLY_RE.match(sentence):
            # The citation trails its own sentence; keep them together.
            merged[-1] = f"{merged[-1]} {sentence}"
            continue
        merged.append(sentence)
    claims: list[str] = []
    for sentence in merged:
        lowered = sentence.lower()
        if any(marker in lowered for marker in BOILERPLATE_SENTENCES):
            continue
        if len(content_tokens(sentence)) < 2:
            continue
        claims.append(sentence)
    return claims


def parse_citations(claim: str, sections: list[dict[str, Any]]) -> list[str]:
    """Return the section ids a claim cites, resolving titles to ids.

    Recognises the shipped formats ``[2.3 Interest Rate Risk, pp. 2-3]`` (title,
    page range), a bare id ``[002]``, and ``section 002``. Titles are matched
    case-insensitively and after whitespace normalisation.

    Args:
        claim: One claim sentence.
        sections: Routed sections as dicts with ``section_id`` and ``title``.

    Returns:
        A list of resolved section ids (empty when the claim cites nothing).
    """
    by_title = {
        " ".join(str(section.get("title", "")).lower().split()): str(
            section.get("section_id")
        )
        for section in sections
    }
    by_id = {
        str(section.get("section_id", "")): str(section.get("section_id", ""))
        for section in sections
    }
    found: list[str] = []
    candidates = [match.group(1) for match in _CITATION_RE.finditer(claim)]
    candidates += [
        match.group(1)
        for match in re.finditer(r"(?i)\bsection\s+([0-9]{1,4})\b", claim)
    ]
    for candidate in candidates:
        lowered = " ".join(candidate.lower().split())
        # A bare number from "Section 5.2" must never be matched against a title: the
        # one-character candidate "5" is a substring of "5 Training", which made a
        # citation to a section the router never sent look like a valid citation.
        title_match_allowed = not lowered.replace(" ", "").isdigit()
        for title, section_id in by_title.items():
            if not title or not title_match_allowed:
                continue
            # A short candidate may only match a title it contains; a long candidate
            # (>= 8 chars) may also be a fragment of a longer title.
            if title in lowered or (len(lowered) >= 8 and lowered in title):
                if section_id not in found:
                    found.append(section_id)
                break
        else:
            first = lowered.split(",")[0].strip()
            if first in by_id and by_id[first] not in found:
                found.append(by_id[first])
    return found


def claim_supported_by_text(claim: str, text: str, threshold: float = 0.8) -> bool:
    """Return True when ``text`` supports ``claim`` by string overlap.

    A claim is supported when (a) every number it states appears in the text and
    (b) at least ``threshold`` of its content tokens appear in the text. Numbers
    are checked separately and strictly: "reviewed monthly" vs "reviewed
    quarterly" is a wrong answer even though most tokens overlap.

    Args:
        claim: One claim sentence.
        text: The cited section text.
        threshold: Fraction of content tokens that must appear.

    Returns:
        True when supported.
    """
    claim_text = _CITATION_RE.sub(" ", claim)
    text_lower = text.lower()
    numbers = _NUMBER_RE.findall(claim_text)
    if numbers and any(number not in text_lower for number in numbers):
        return False
    tokens = content_tokens(claim_text)
    if not tokens:
        return False
    if " ".join(claim_text.lower().split()) in " ".join(text_lower.split()):
        return True
    text_tokens = set(content_tokens(text))
    overlap = sum(1 for token in tokens if token in text_tokens) / len(tokens)
    return overlap >= threshold


@dataclass
class ClaimCheck:
    """The verdict for one claim.

    Attributes:
        claim: The claim sentence.
        cites: Section ids the claim cites (empty when uncited).
        supported: True when the string check / judge supports it.
        judged: True when a model judge produced the verdict.
        reason: Short machine-readable reason.
    """

    claim: str
    cites: list[str] = field(default_factory=list)
    supported: bool = False
    judged: bool = False
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form of this check."""
        return {
            "claim": self.claim[:300],
            "cites": self.cites,
            "supported": self.supported,
            "judged": self.judged,
            "reason": self.reason,
        }


@dataclass
class FaithfulnessResult:
    """Aggregate faithfulness for one answer.

    Attributes:
        claims: Per-claim checks.
        citations_total: Number of distinct (claim, cited section) pairs.
        citations_precise: Pairs whose section text supports the claim.
    """

    claims: list[ClaimCheck] = field(default_factory=list)
    citations_total: int = 0
    citations_precise: int = 0
    citations_unrouted: int = 0

    @property
    def claims_total(self) -> int:
        """Number of claims measured."""
        return len(self.claims)

    @property
    def claims_supported(self) -> int:
        """Number of supported claims."""
        return sum(1 for check in self.claims if check.supported)

    @property
    def claims_uncited(self) -> int:
        """Number of claims with no citation."""
        return sum(1 for check in self.claims if not check.cites)

    @property
    def refused(self) -> bool:
        """True when the answer asserted no claim at all."""
        return not self.claims

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form of this result."""
        return {
            "claims_total": self.claims_total,
            "claims_supported": self.claims_supported,
            "claims_uncited": self.claims_uncited,
            "citations_total": self.citations_total,
            "citations_precise": self.citations_precise,
            "citations_unrouted": self.citations_unrouted,
            "refused": self.refused,
            "claims": [check.to_dict() for check in self.claims],
        }


def claim_passages(answer: str, routed_sections: list[dict[str, Any]]) -> dict[str, str]:
    """Return the passage text each claim is checked against.

    The cited sections when the claim cites any, otherwise the whole routed
    context (an uncited claim is still checked, and still counted as uncited).

    Args:
        answer: Generated answer text.
        routed_sections: Routed sections as dicts with ``section_id``, ``title``
            and ``context``.

    Returns:
        Claim -> passage text.
    """
    context_by_id = {
        str(section.get("section_id", "")): str(section.get("context") or "")
        for section in routed_sections
    }
    union_context = "\n".join(text for text in context_by_id.values() if text)
    passages: dict[str, str] = {}
    for claim in split_claims(answer):
        cites = parse_citations(claim, routed_sections)
        passages[claim] = (
            "\n".join(context_by_id.get(section_id, "") for section_id in cites)
            if cites
            else union_context
        )
    return passages


def measure_faithfulness(
    answer: str,
    routed_sections: list[dict[str, Any]],
    *,
    judge_verdicts: dict[str, bool] | None = None,
) -> FaithfulnessResult:
    """Measure faithfulness and citation precision for one answer.

    Args:
        answer: Generated answer text.
        routed_sections: Routed sections as dicts with ``section_id``, ``title``
            and ``context`` (the passage text the generator was given).
        judge_verdicts: Optional claim -> supported verdicts from a model judge.
            When a claim has a verdict here it overrides the string check and is
            marked ``judged``.

    Returns:
        The per-claim checks plus citation counts.
    """
    result = FaithfulnessResult()
    context_by_id = {
        str(section.get("section_id", "")): str(section.get("context") or "")
        for section in routed_sections
    }
    union_context = "\n".join(text for text in context_by_id.values() if text)

    for claim in split_claims(answer):
        cites = parse_citations(claim, routed_sections)
        brackets = _CITATION_RE.findall(claim)
        if len(brackets) > len(cites):
            result.citations_unrouted += len(brackets) - len(cites)
        text = (
            "\n".join(context_by_id.get(section_id, "") for section_id in cites)
            if cites
            else union_context
        )
        if judge_verdicts is not None and claim in judge_verdicts:
            supported = bool(judge_verdicts[claim])
            judged = True
            reason = "judge_supported" if supported else "judge_unsupported"
        elif not text:
            supported = False
            judged = False
            reason = "no_context"
        else:
            supported = claim_supported_by_text(claim, text)
            judged = False
            reason = "overlap" if supported else "no_overlap"
        result.claims.append(
            ClaimCheck(
                claim=claim,
                cites=cites,
                supported=supported,
                judged=judged,
                reason=reason,
            )
        )
        for section_id in cites:
            result.citations_total += 1
            section_text = context_by_id.get(section_id, "")
            if section_text and claim_supported_by_text(claim, section_text):
                result.citations_precise += 1
    return result
