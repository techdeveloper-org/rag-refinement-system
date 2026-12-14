"""Per-stage diagnostics for the RAG pipeline.

The benchmark measures each stage separately so a failure can be attributed
instead of guessed:

    parse → TOC extraction (scenario A/B/C) → section summaries → routing
          → retrieval-within-scope → answer → token accounting

The routing stage calls a model. The reader stage uses whatever generator the
configured provider uses: the deterministic extractive reader when
``LLM_PROVIDER=offline`` (so the retrieval claim can be measured independently of
generation quality), and the shipped hosted generator otherwise, so the answer
metrics describe the real answer path (BLOCKERS B3).
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from benchmark.questions import normalize
from ingestion.parser import ParseError, PyMuPDFParser
from ingestion.toc_extractor import TocEntry, extract_toc

__all__ = [
    "CaseOutcome",
    "DocumentStage",
    "fuse_with_evidence",
    "generate_answer",
    "prepare_document",
    "route_case",
    "score_answer",
    "section_summary",
    "tokens_in",
]

_log = logging.getLogger(__name__)

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


class RouterLLMProtocol(Protocol):
    """Protocol the benchmark needs from a routing LLM (matches ``router.llm``)."""

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Return the model's raw text reply."""
        ...


@dataclass
class DocumentStage:
    """Everything the benchmark learned about one document before routing.

    Attributes:
        doc_id: Corpus id.
        page_count: Parsed page count (0 when the file could not be parsed).
        scenario: ``A`` (bookmarks), ``B`` (heuristic), ``C`` (no structure).
        toc: TOC entries as dicts (``section_id``, ``title``, ``level``,
            ``page_start``, ``page_end``, ``summary``).
        pages: One-based page text (index 0 is page 1).
        error: Parse/rejection message when the document could not be used.
        parse_ms: Wall time spent parsing + extracting the TOC.
    """

    doc_id: str
    page_count: int = 0
    scenario: str = "C"
    toc: list[dict[str, Any]] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    error: str | None = None
    parse_ms: float = 0.0

    @property
    def toc_success(self) -> bool:
        """True when a usable TOC (>= 3 sections) was extracted."""
        return self.error is None and len(self.toc) >= 3

    def page_range_text(self, start: int, end: int) -> str:
        """Return the concatenated text of pages ``start..end`` (one-based, inclusive)."""
        low = max(1, start)
        high = min(len(self.pages), end)
        return "\n".join(self.pages[low - 1 : high])


def tokens_in(text: str) -> int:
    """Approximate token count used for the token-reduction metric.

    Four characters per token is the standard rough estimate for English; using a
    single estimator for both sides keeps the *ratio* honest even if the absolute
    count is approximate.
    """
    return max(1, math.ceil(len(text) / 4)) if text.strip() else 0


def section_summary(title: str, text: str, limit: int = 320) -> str:
    """Return a short extractive summary for a section (no model call).

    Args:
        title: Section heading.
        text: Section body text.
        limit: Maximum characters of the summary.

    Returns:
        One or two leading sentences, whitespace-collapsed.
    """
    cleaned = re.sub(r"\s+", " ", text).strip()
    if not cleaned:
        return ""
    sentences: list[str] = []
    for raw in _SENTENCE_SPLIT.split(cleaned):
        sentence = raw.strip()
        if len(sentence) < 25:
            continue
        sentences.append(sentence)
        if sum(len(s) for s in sentences) >= limit:
            break
    summary = " ".join(sentences)[:limit].strip()
    if not summary:
        summary = cleaned[:limit]
    if summary.lower().startswith(normalize(title)[:12]):
        return summary
    return summary


def _section_dicts(entries: tuple[TocEntry, ...], pages: list[str]) -> list[dict[str, Any]]:
    """Convert TOC entries into the dict shape the router expects, with summaries.

    The ``summary`` is the digest ingestion persists for the same section
    (``extractive snippet | tf-idf keyword tail``), not a benchmark-only rendering:
    the router must score the digest a customer's document actually produces. See
    ``tests/test_benchmark_digest_fidelity.py``.
    """
    from ingestion.pipeline import _build_section_rows

    bodies = [
        "\n".join(pages[max(0, entry.page_start - 1) : entry.page_end]) for entry in entries
    ]
    rows = _build_section_rows("benchmark", "benchmark", entries, section_texts=bodies)
    out: list[dict[str, Any]] = []
    for ordinal, (entry, pair) in enumerate(zip(entries, rows, strict=True), start=1):
        row, _entry = pair
        out.append(
            {
                "section_id": f"sec_{_stable_id(entry.title, ordinal)}",
                "title": entry.title,
                "level": entry.level,
                "page_start": entry.page_start,
                "page_end": entry.page_end,
                "summary": row.summary,
            }
        )
    return out


def _stable_id(title: str, ordinal: int) -> str:
    """Return a deterministic short section id (mirrors production's id shape)."""
    import hashlib

    digest = hashlib.sha256(f"{ordinal}:{title}".encode()).hexdigest()[:10]
    return f"{ordinal:03d}{digest}"


def prepare_document(doc_id: str, path: Path) -> DocumentStage:
    """Parse a document and extract its TOC.

    Args:
        doc_id: Corpus identifier.
        path: Path to the cached file.

    Returns:
        A :class:`DocumentStage`; parse failures are captured in ``error`` rather
        than raised, because an angry rejection of a corrupt file is a *correct*
        behaviour the benchmark must count.
    """
    started = time.perf_counter()
    stage = DocumentStage(doc_id=doc_id)
    data = path.read_bytes()
    try:
        parsed = PyMuPDFParser().parse(data)
    except (ParseError, RuntimeError, ValueError) as exc:
        stage.error = f"{type(exc).__name__}: {exc}"[:300]
        stage.parse_ms = (time.perf_counter() - started) * 1000
        return stage
    pages = [page.text for page in parsed.pages]
    try:
        toc = extract_toc(parsed)
    except Exception as exc:  # noqa: BLE001 - a TOC bug must not abort the run
        _log.warning("%s: TOC extraction failed: %s", doc_id, exc)
        stage.error = f"toc: {type(exc).__name__}: {exc}"[:300]
        stage.parse_ms = (time.perf_counter() - started) * 1000
        return stage
    stage.page_count = parsed.page_count
    stage.pages = pages
    stage.scenario = toc.scenario
    stage.toc = _section_dicts(toc.entries, pages)
    stage.parse_ms = (time.perf_counter() - started) * 1000
    return stage


async def route_case(
    stage: DocumentStage,
    query: str,
    llm: RouterLLMProtocol,
    *,
    confidence_threshold: float = 0.7,
    max_sections: int = 3,
) -> dict[str, Any]:
    """Route one query against one document through the production router package.

    Args:
        stage: The prepared document (must have a TOC).
        query: The benchmark question.
        llm: Routing LLM implementation.
        confidence_threshold: High-confidence inclusion threshold.
        max_sections: Maximum sections to return.

    Returns:
        The router output dict plus ``ms`` (wall time) and ``routed_ids``.
    """
    from router import route as route_query

    started = time.perf_counter()
    output = await route_query(
        query,
        stage.doc_id,
        stage.toc,
        tenant_id="benchmark",
        llm=llm,
        confidence_threshold=confidence_threshold,
        max_sections=max_sections,
    )
    elapsed = (time.perf_counter() - started) * 1000
    # RouterOutput carries parallel lists: ids, page ranges, confidences.
    ids = [str(section_id) for section_id in output.get("relevant_sections", [])]
    confidences = [float(value) for value in output.get("confidence", [])]
    ranges = [list(pair) for pair in output.get("page_ranges", [])]
    merged = []
    for index, section_id in enumerate(ids):
        merged.append(
            {
                "section_id": section_id,
                "confidence": confidences[index] if index < len(confidences) else 0.0,
                "page_range": ranges[index] if index < len(ranges) else [],
            }
        )
    output["routed_ids"] = ids
    output["routed_sections"] = merged
    output["ms"] = round(elapsed, 2)
    return output


def toc_records(stage: DocumentStage) -> dict[str, Any]:
    """Return the document's sections as ``SectionRecord`` objects keyed by id."""
    from backend.app.api.interfaces import SectionRecord

    records: dict[str, SectionRecord] = {}
    for section in stage.toc:
        section_id = str(section["section_id"])
        records[section_id] = SectionRecord(
            section_id=section_id,
            tenant_id="benchmark",
            title=str(section["title"]),
            level=int(section.get("level", 1)),
            page_start=int(section["page_start"]),
            page_end=int(section["page_end"]),
            summary=str(section.get("summary", "")),
        )
    return records


def section_evidence(stage: DocumentStage, query: str) -> dict[str, float]:
    """Score every section of the document against the query (BM25, no vectors).

    Mirrors the production ``section_scorer`` hook: it looks at the section's real
    body text, not just the TOC digest, which is what lets evidence recover a
    section whose vocabulary never appears in the title or summary.

    Args:
        stage: Prepared document.
        query: The user query.

    Returns:
        ``{section_id: score}`` normalised to ``[0, 1]`` by the best score.
    """
    from retrieval.lexical import BM25Index, tokenize

    chunks: list[dict[str, object]] = []
    for section in stage.toc:
        body = stage.page_range_text(int(section["page_start"]), int(section["page_end"]))
        chunks.append(
            {
                "chunk_id": str(section["section_id"]),
                "section_id": str(section["section_id"]),
                "page": int(section["page_start"]),
                # Title repeated: a heading hit is the strongest structural signal.
                "text": " ".join([str(section["title"])] * 3) + " " + body,
            }
        )
    if not chunks:
        return {}
    index = BM25Index.from_chunks(chunks)
    hits = index.score(tokenize(query))
    if not hits:
        return {}
    best = hits[0].score or 1.0
    return {hit.chunk_id: float(hit.score) / best for hit in hits}


def fuse_with_evidence(
    stage: DocumentStage,
    query: str,
    output: dict[str, Any],
    *,
    confidence_threshold: float = 0.7,
    max_sections: int = 3,
) -> list[dict[str, Any]]:
    """Apply the production evidence-fusion step to a router output.

    This calls the *shipped* functions
    (``backend.app.adapters.router._routed_sections_from_output`` and
    ``_fuse_evidence``) so the benchmark measures the real ``/v1/route``
    behaviour rather than a benchmark-only re-implementation.

    Args:
        stage: Prepared document.
        query: The user query.
        output: The router output dict.
        confidence_threshold: Inclusion threshold passed to the fusion step.
        max_sections: Maximum sections after fusion.

    Returns:
        Fused sections as dicts (``section_id``, ``confidence``).
    """
    from retrieval.query import tokenize

    from backend.app.adapters.router import (
        _fuse_evidence,
        _routed_sections_from_output,
    )

    records = toc_records(stage)
    routed = _routed_sections_from_output(output, records, stage.doc_id)
    evidence = section_evidence(stage, query)
    if not evidence:
        return [{"section_id": item.section_id, "confidence": item.confidence} for item in routed]
    fused = _fuse_evidence(
        routed,
        evidence,
        records,
        stage.doc_id,
        confidence_threshold,
        max_sections,
        query_terms=frozenset(tokenize(query)),
    )
    return [{"section_id": item.section_id, "confidence": item.confidence} for item in fused]


def scope_text(stage: DocumentStage, routed_ids: list[str]) -> str:
    """Return the concatenated text of the routed sections.

    Args:
        stage: Prepared document.
        routed_ids: Section ids selected by the router.

    Returns:
        The routed scope text (empty when nothing was routed).
    """
    by_id = {str(section["section_id"]): section for section in stage.toc}
    chunks: list[str] = []
    for section_id in routed_ids:
        section = by_id.get(section_id)
        if section is None:
            continue
        chunks.append(stage.page_range_text(int(section["page_start"]), int(section["page_end"])))
    return "\n".join(chunks)


REFUSAL_MARKERS: tuple[str, ...] = (
    "no answer is asserted",
    "no section met the routing confidence threshold",
    "no passage text was available",
)
"""Phrases the production extractive generator emits when it declines to answer.

Kept in sync with ``backend/app/adapters/generation.py``; a refusal is the
*correct* output for an unanswerable question, so it must be detectable.
"""

HOSTED_REFUSAL_MARKERS: tuple[str, ...] = (
    "does not contain the answer",
    "does not contain enough information",
    "does not say",
    "does not mention",
    "does not provide",
    "no information",
    "not enough information",
    "insufficient information",
    "cannot be answered",
    "cannot answer",
    "can't answer",
    "unable to answer",
    "not answerable",
)
"""Phrases a hosted generator uses to decline.

Both shipped generation prompts (``router.prompts.GENERATION_SYSTEM_PROMPT`` and
``backend/app/adapters/generation.py::_SYSTEM_PROMPT``) tell the model to "say so
plainly" when the context does not answer the question, which produces these
phrasings rather than the extractive ``REFUSAL_MARKERS``. Detecting a hosted
refusal is what makes ``refusal_rate`` measurable with a real model (BLOCKERS B3).
"""

OFFLINE_PROVIDERS: frozenset[str] = frozenset({"", "offline", "deterministic", "local"})
"""``LLM_PROVIDER`` values that select the deterministic answerer."""


def resolve_llm_provider(provider: str | None = None) -> str:
    """Return the canonical-ish provider name this run uses.

    Args:
        provider: Explicit override; when empty, ``$LLM_PROVIDER`` is read and
            ``offline`` is the fallback (the same default the runner uses).

    Returns:
        Lower-cased provider name (``offline`` when none is configured).
    """
    import os

    chosen = (provider or os.environ.get("LLM_PROVIDER") or "offline").strip().lower()
    return chosen or "offline"


def build_answer_generator(provider: str | None = None) -> tuple[Any, str]:
    """Build the answerer the shipped API would use for ``provider``.

    The offline path keeps :class:`ExtractiveGenerationLLM` (no key, no network).
    Every other provider goes through
    :func:`backend.app.providers.registry.build_generation`, so the benchmark
    measures the product's generation path instead of an offline reader
    (BLOCKERS B3).

    Args:
        provider: ``LLM_PROVIDER`` value or explicit override.

    Returns:
        ``(generator, human_readable_name)``; the name is what the report's
        provider triple records, so it must say which generator actually ran.

    Raises:
        ProviderError: When the provider is hosted and its credentials are missing.
    """
    chosen = resolve_llm_provider(provider)
    if chosen in OFFLINE_PROVIDERS:
        from backend.app.adapters.generation import ExtractiveGenerationLLM

        return (
            ExtractiveGenerationLLM(min_query_coverage=answerer_min_query_coverage()),
            "ExtractiveGenerationLLM (offline, deterministic)",
        )
    from backend.app.providers.registry import build_generation

    generator = build_generation(chosen)
    name = f"{generator.__class__.__name__} via build_generation({chosen})"
    return generator, name


def answer_is_refusal(answer: str, provider: str | None = None) -> bool:
    """Return True when ``answer`` declines to assert an answer.

    The offline answerer emits its own fixed phrases; a hosted model declines in
    natural language, so it is matched against
    :data:`HOSTED_REFUSAL_MARKERS` instead. Both lists are checked for a hosted
    provider because a hosted model may echo the extractive wording.

    Args:
        answer: Generated answer text.
        provider: ``LLM_PROVIDER`` value or explicit override.

    Returns:
        True for a refusal.
    """
    lowered = answer.lower()
    if any(marker in lowered for marker in REFUSAL_MARKERS):
        return True
    if resolve_llm_provider(provider) in OFFLINE_PROVIDERS:
        return False
    return any(marker in lowered for marker in HOSTED_REFUSAL_MARKERS)


def answerer_min_query_coverage() -> float:
    """Return the answerability threshold the shipped API would use.

    ``POST /v1/answer`` builds the extractive answerer from
    ``Settings.extractive_min_query_coverage``. The benchmark must use the same value,
    otherwise its refusal numbers describe a configuration no deployment runs (the
    gate used to default to ``0`` here, which silently disabled abstention).

    ``EXTRACTIVE_MIN_QUERY_COVERAGE`` overrides it for dev-split A/B sweeps.

    Returns:
        Fraction of the question's content terms the evidence must cover.
    """
    import os

    override = os.environ.get("EXTRACTIVE_MIN_QUERY_COVERAGE", "").strip()
    if override:
        return float(override)
    from backend.app.settings import get_settings

    return float(get_settings().extractive_min_query_coverage)


async def generate_answer(
    stage: DocumentStage,
    question: str,
    routed: list[dict[str, Any]],
    provider: str | None = None,
    generator: Any | None = None,
) -> tuple[str, bool]:
    """Answer a question with the generator the configured provider uses.

    ``LLM_PROVIDER=offline`` uses ``ExtractiveGenerationLLM``, the deterministic
    reader that serves ``POST /v1/answer`` offline; every other provider uses the
    shipped hosted generator (BLOCKERS B3).

    Args:
        stage: Prepared document.
        question: The benchmark question.
        routed: Router output ``routed_sections`` entries (id + confidence).
        provider: ``LLM_PROVIDER`` value or explicit override.
        generator: Pre-built generator to reuse (the runner builds it once so one
            instance, and its pacing, is shared across every case). When omitted a
            generator is built for ``provider``.

    Returns:
        ``(answer_text, refused)``.
    """
    from backend.app.api.interfaces import RoutedSection

    by_id = {str(section["section_id"]): section for section in stage.toc}
    sections: list[RoutedSection] = []
    for entry in routed:
        section_id = str(entry.get("section_id", ""))
        record = by_id.get(section_id)
        if record is None:
            continue
        sections.append(
            RoutedSection(
                section_id=section_id,
                title=str(record["title"]),
                page_start=int(record["page_start"]),
                page_end=int(record["page_end"]),
                confidence=float(entry.get("confidence", 0.0) or 0.0),
                document_id=stage.doc_id,
                context=stage.page_range_text(int(record["page_start"]), int(record["page_end"])),
            )
        )
    if generator is None:
        generator, _name = build_answer_generator(provider)
    fragments = [chunk async for chunk in generator.stream_answer(question, sections)]
    text = "".join(fragments).strip()
    return text, answer_is_refusal(text, provider)


_STEM_SUFFIXES: tuple[str, ...] = (
    "ingly",
    "edly",
    "ings",
    "ing",
    "ions",
    "ion",
    "ness",
    "ed",
    "es",
    "ly",
    "s",
)
"""Suffixes stripped by :func:`stem` for keyword matching.

The correctness check was written against the offline extractive answerer, which
quotes the document verbatim, so a literal keyword had to appear. A hosted model
paraphrases ("the models were trained" for the keyword "training"), and scoring that
as wrong is a measurement error, not a quality signal: it would have reported a
false answer-correctness failure for a correct answer. Stemming is applied to BOTH
sides, for every provider, and the 0.70 threshold is unchanged (ADR-0020).
"""


def stem(token: str) -> str:
    """Strip one common English suffix so inflections compare equal.

    Args:
        token: A lower-case alphanumeric token.

    Returns:
        The stemmed token (unchanged when no suffix applies).
    """
    for suffix in _STEM_SUFFIXES:
        if len(token) > len(suffix) + 2 and token.endswith(suffix):
            return token[: -len(suffix)]
    return token


def keyword_covered(keyword: str, answer_norm: str) -> bool:
    """Return True when ``keyword`` is present in the answer, allowing inflection.

    Args:
        keyword: An expected keyword from the case ground truth.
        answer_norm: The normalised answer text (``benchmark.questions.normalize``).

    A whole token match is required (not a substring): "rain" must not match inside
    "training". The stem comparison is what lets "training"/"trained"/"trains" all
    satisfy the keyword "training".

    Returns:
        True when the keyword's stem appears as a whole token in the answer.
    """
    target = stem(keyword)
    return any(stem(token) == target for token in answer_norm.split())


def score_answer(case: Any, answer: str, refused: bool) -> dict[str, Any]:
    """Score a generated answer against the case ground truth.

    Args:
        case: The :class:`benchmark.questions.QuestionCase`.
        answer: Generated answer text.
        refused: True when the generator declined to assert an answer.

    Returns:
        ``{"correct": bool, "refused": bool, "reason": str}``.
    """
    if case.qtype in {"unanswerable", "negation"}:
        return {
            "correct": refused,
            "refused": refused,
            "reason": "refused" if refused else "answered_an_unanswerable",
        }
    if refused:
        return {"correct": False, "refused": True, "reason": "refused_answerable"}
    answer_norm = normalize(answer)
    missing = [
        kw for kw in case.expected_keywords if not keyword_covered(kw, answer_norm)
    ]
    covered = 1 - len(missing) / max(1, len(case.expected_keywords))
    answer_span = str(case.meta.get("answer_span", ""))
    span_hit = bool(answer_span) and normalize(answer_span) in answer_norm
    correct = span_hit or covered >= 0.7
    return {
        "correct": correct,
        "refused": False,
        "reason": "span" if span_hit else f"keyword_coverage={covered:.2f}",
    }


def snippet_in_scope(case: Any, scope: str) -> bool:
    """Return True when the expected snippet's keywords are present in the scope."""
    if not case.expected_keywords:
        return False
    scope_norm = normalize(scope)
    hits = sum(1 for kw in case.expected_keywords if kw in scope_norm)
    return hits / len(case.expected_keywords) >= 0.7


@dataclass
class CaseOutcome:
    """The measured outcome of one benchmark case."""

    case_id: str
    doc_id: str
    qtype: str
    mode: str
    domain: str
    language: str
    question: str
    fallback: bool
    routed_ids: list[str]
    recall_at_1: bool = False
    recall_at_3: bool = False
    coverage: float = 0.0
    snippet_hit: bool = False
    correct: bool = False
    refused: bool = False
    reason: str = ""
    route_ms: float = 0.0
    scope_tokens: int = 0
    full_tokens: int = 0
    answer: str = ""
    faith_claims_total: int = 0
    faith_claims_supported: int = 0
    faith_claims_uncited: int = 0
    faith_claims_judged: int = 0
    citation_total: int = 0
    citation_precise: int = 0
    citation_unrouted: int = 0
    hierarchical: bool = False
    hierarchy_stages: int = 0
    route_confidence: float = 0.0

    @property
    def answerable(self) -> bool:
        """True for cases that have a ground-truth section."""
        return self.qtype not in {"unanswerable", "negation"}

    def to_dict(self) -> dict[str, Any]:
        """Return the JSON form of the outcome."""
        return {
            "case_id": self.case_id,
            "doc_id": self.doc_id,
            "qtype": self.qtype,
            "mode": self.mode,
            "domain": self.domain,
            "language": self.language,
            "question": self.question,
            "fallback": self.fallback,
            "routed_ids": self.routed_ids,
            "recall_at_1": self.recall_at_1,
            "recall_at_3": self.recall_at_3,
            "coverage": round(self.coverage, 3),
            "snippet_hit": self.snippet_hit,
            "correct": self.correct,
            "refused": self.refused,
            "reason": self.reason,
            "route_ms": self.route_ms,
            "scope_tokens": self.scope_tokens,
            "full_tokens": self.full_tokens,
            "answer": self.answer[:400],
            "hierarchical": self.hierarchical,
            "hierarchy_stages": self.hierarchy_stages,
            "route_confidence": round(self.route_confidence, 4),
            "faithfulness": {
                "claims_total": self.faith_claims_total,
                "claims_supported": self.faith_claims_supported,
                "claims_uncited": self.faith_claims_uncited,
                "claims_judged": self.faith_claims_judged,
                "citations_total": self.citation_total,
                "citations_precise": self.citation_precise,
                "citations_unrouted": self.citation_unrouted,
            },
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CaseOutcome:
        """Rebuild an outcome from :meth:`to_dict` output (journal resume).

        The journal is written as each case finishes, so a resumed run has to be able
        to reconstruct the metric inputs exactly. Anything missing falls back to the
        dataclass default, which keeps an older journal readable instead of aborting a
        pass that has already been paid for.

        Args:
            payload: One journal record.

        Returns:
            The outcome it describes.
        """
        faith = payload.get("faithfulness") or {}

        def _number(key: str, default: float = 0.0) -> float:
            try:
                return float(payload.get(key, default))
            except (TypeError, ValueError):
                return default

        def _count(key: str) -> int:
            try:
                return int(faith.get(key, 0) or 0)
            except (TypeError, ValueError):
                return 0

        return cls(
            case_id=str(payload.get("case_id", "")),
            doc_id=str(payload.get("doc_id", "")),
            qtype=str(payload.get("qtype", "")),
            mode=str(payload.get("mode", "")),
            domain=str(payload.get("domain", "unknown")),
            language=str(payload.get("language", "en")),
            question=str(payload.get("question", "")),
            fallback=bool(payload.get("fallback", False)),
            routed_ids=[str(item) for item in payload.get("routed_ids") or []],
            recall_at_1=bool(payload.get("recall_at_1", False)),
            recall_at_3=bool(payload.get("recall_at_3", False)),
            coverage=_number("coverage"),
            snippet_hit=bool(payload.get("snippet_hit", False)),
            correct=bool(payload.get("correct", False)),
            refused=bool(payload.get("refused", False)),
            reason=str(payload.get("reason", "")),
            route_ms=_number("route_ms"),
            scope_tokens=int(_number("scope_tokens")),
            full_tokens=int(_number("full_tokens")),
            answer=str(payload.get("answer", "")),
            faith_claims_total=_count("claims_total"),
            faith_claims_supported=_count("claims_supported"),
            faith_claims_uncited=_count("claims_uncited"),
            faith_claims_judged=_count("claims_judged"),
            citation_total=_count("citations_total"),
            citation_precise=_count("citations_precise"),
            citation_unrouted=_count("citations_unrouted"),
            hierarchical=bool(payload.get("hierarchical", False)),
            hierarchy_stages=int(_number("hierarchy_stages")),
            route_confidence=_number("route_confidence"),
        )
