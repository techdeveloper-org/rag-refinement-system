"""Self-study Q&A dataset generation over ingested documents (STORY-039).

A plain chunk index answers "what does page 14 say"; it does not answer
"quiz me on my resume". This module turns every ingested document into a
retrievable question/answer dataset: after the section pipeline commits, each
section's text is sent to an LLM (Google Gemini when ``GEMINI_API_KEY`` is
configured, a deterministic offline generator otherwise) which proposes the
questions a reader could ask about that section, with grounded answers. The
questions are embedded through the SAME embedder as document chunks (one vector
space, ADR-6) and upserted into the Qdrant collection with payload
``kind="qa_pair"``, while the pairs themselves are persisted in the ``qa_pairs``
table for export and display.

Retrieval integration contract:
- a QA point carries ``section_id``/``doc_id``/``tenant_id``/``page`` exactly
  like a chunk point, so dense hits on a generated question flow through the
  existing FR-013 section fusion and routing evidence untouched;
- the passage text served to generation is ``"Q: <question>\\nA: <answer>"`` so
  an answer synthesizer grounds on the stored answer, not on the question.

No provider key is ever hardcoded; the Gemini key is read from the environment
via settings and the offline generator needs no network at all (CI default).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ingestion.tokenization import TOKEN_RE

_logger = logging.getLogger(__name__)

QA_POINT_KIND = "qa_pair"
"""Qdrant payload discriminator for generated question/answer points."""

DEFAULT_QA_PER_SECTION = 3
"""Default number of question/answer pairs generated per section."""

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
"""Gemini model used for Q&A generation when ``GEMINI_MODEL`` is unset."""

_GEMINI_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

_MAX_QUESTION_CHARS = 300
"""Question length ceiling; longer proposals are dropped as malformed."""

_CLOZE_SENTENCE_CHARS = 200
"""Max sentence length for a cloze MCQ; longer sentences render badly as
quiz stems and get skipped in favour of a short_answer item."""

_MAX_STUDY_ANSWER_CHARS = 280
"""Display budget for a short_answer study item; answers are trimmed to a
sentence/clause boundary so study cards stay readable."""

_MAX_ANSWER_CHARS = 1200
"""Answer length ceiling; longer answers are truncated to this budget."""

_MAX_SECTION_CHARS = 6000
"""Section text truncation before it is sent to the generator provider."""

_PROMPT_TEMPLATE = """You create study questions from one section of a document.

Section title: {title}
Section text:
\"\"\"
{text}
\"\"\"

Distractor material (sentences from OTHER sections of the same document - use
them only as WRONG multiple-choice options, never as answers):
\"\"\"
{distractors}
\"\"\"

Write {count} study items a reader of THIS section could be quizzed on. Rules:
- Alternate the format: odd items are {{"type": "short_answer"}}, even items are
  {{"type": "mcq"}}.
- short_answer item: {{"type": "short_answer", "question": ..., "answer": ...}}
  - question self-contained (no "this section", no page references);
  - answer grounded ONLY in the section text, 1-3 sentences.
- mcq item: {{"type": "mcq", "question": ..., "options": ["...", "...", "...", "..."],
  "answer_index": <0-3>}}
  - exactly 4 options; the correct one comes from the section text;
  - the 3 distractors must be plausible but clearly wrong, drawn from the
    distractor material or paraphrases of other facts;
  - answer_index is the 0-based position of the correct option.
- Respond with STRICT JSON only: {{"pairs": [...]}}
"""


SHORT_ANSWER_TYPE = "short_answer"
"""Discriminator for grounded open-question items (the RAG-grounding format)."""

MCQ_TYPE = "mcq"
"""Discriminator for multiple-choice items (the quiz-product format)."""

MCQ_OPTION_COUNT = 4
"""Every MCQ item carries exactly this many options."""


@dataclass(frozen=True)
class QaDraft:
    """A generator's raw proposal for one study item, before ids are assigned.

    Attributes:
        question: The self-contained question text.
        answer: The section-grounded answer (for MCQ items: the correct
            option's text, so RAG grounding still works from the same field).
        question_type: ``short_answer`` or ``mcq``.
        options: The MCQ options in display order; None for short_answer.
        answer_index: Zero-based index of the correct option; None otherwise.
    """

    question: str
    answer: str
    question_type: str = SHORT_ANSWER_TYPE
    options: tuple[str, ...] | None = None
    answer_index: int | None = None


@dataclass(frozen=True)
class QaPairRow:
    """One generated study item destined for the ``qa_pairs`` table.

    Attributes:
        qa_id: Deterministic id (``qa_<hex>``) derived from doc + question, so a
            re-ingest re-upserts the same Qdrant points idempotently.
        doc_id: Owning document.
        tenant_id: Owning tenant (IDOR isolation key).
        section_id: Section the item was generated from (routing/citation key).
        page: One-based page the section starts on.
        question: The generated, self-contained question.
        answer: The generated, section-grounded answer (for MCQ items this is
            the correct option's text).
        question_type: ``short_answer`` or ``mcq``.
        options: The four MCQ options in display order; None for short_answer.
        answer_index: Zero-based index of the correct option; None otherwise.
    """

    qa_id: str
    doc_id: str
    tenant_id: str
    section_id: str
    page: int
    question: str
    answer: str
    question_type: str = SHORT_ANSWER_TYPE
    options: tuple[str, ...] | None = None
    answer_index: int | None = None


@runtime_checkable
class QaGenerator(Protocol):
    """Port for per-section study-item generation (short-answer + MCQ)."""

    def generate(
        self,
        title: str,
        text: str,
        count: int,
        distractor_texts: list[str] | None = None,
    ) -> list[QaDraft]:
        """Propose up to ``count`` study items for one section.

        Args:
            title: Section title.
            text: Section body text.
            count: Maximum items to return.
            distractor_texts: Sentences from OTHER sections of the same
                document, offered as WRONG multiple-choice option material.
        """
        ...  # pragma: no cover - Protocol definition only


@runtime_checkable
class QaPairStore(Protocol):
    """Port for persisting generated pairs (durable, per-document replace)."""

    def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[QaPairRow]) -> int:
        """Replace all stored pairs for one document with ``rows``."""
        ...  # pragma: no cover - Protocol definition only


@runtime_checkable
class QaEmbedder(Protocol):
    """Port for the embedding adapter (same vector space as chunks, ADR-6)."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed the given texts into ``EMBEDDING_DIM`` unit vectors."""
        ...  # pragma: no cover - Protocol definition only


@runtime_checkable
class QaVectorStore(Protocol):
    """Port for the Qdrant-facing vector store (chunk upsert contract)."""

    def upsert_points(self, points: list[dict[str, object]]) -> int:
        """Idempotently upsert point dicts ``{id, vector, payload}``."""
        ...  # pragma: no cover - Protocol definition only


@runtime_checkable
class QaQueryStore(Protocol):
    """Read-side port over the persisted pairs (API display/export surface)."""

    def qa_pair_counts(self, tenant_id: str, doc_ids: list[str]) -> dict[str, int]:
        """Count pairs per document in one grouped query."""
        ...  # pragma: no cover - Protocol definition only

    def list_qa_pairs(
        self, tenant_id: str, doc_id: str, *, limit: int = 200, offset: int = 0
    ) -> list[QaPairRow]:
        """List a document's pairs ordered by page."""
        ...  # pragma: no cover - Protocol definition only


def _clean(text: str) -> str:
    """Collapse whitespace in a generated string."""
    return re.sub(r"\s+", " ", str(text)).strip()


class OfflineQaGenerator:
    """Deterministic, network-free question/answer generator.

    For each of a section's salient keywords it emits one definition-style
    question whose answer is the first sentence of the section containing that
    keyword. It is NOT as fluent as an LLM generator, but it is fully
    deterministic (CI/e2e), needs no credentials, and always yields grounded
    answers because they are verbatim section sentences.
    """

    def __init__(self) -> None:
        """Import the shared offline stopword list lazily."""
        from backend.app.adapters.generation import _OFFLINE_STOPWORDS

        self._stopwords = _OFFLINE_STOPWORDS

    def generate(
        self,
        title: str,
        text: str,
        count: int,
        distractor_texts: list[str] | None = None,
    ) -> list[QaDraft]:
        """Propose up to ``count`` keyword-grounded study items for a section.

        Items alternate short_answer / mcq. MCQ distractors come from the
        supplied other-section sentences (deterministically chosen), falling
        back to other sentences of the same section.

        Args:
            title: Section title (used to name the subject in each question).
            text: Section body text.
            count: Maximum items to return.
            distractor_texts: Other sections' sentences for wrong options.

        Returns:
            Up to ``count`` items; empty when the text is too short to ground
            a question.
        """
        body = _clean(text)
        if len(body) < 80 or count <= 0:
            return []
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
        if not sentences:
            return []
        keyword_texts = " ".join(sentences)
        seen: set[str] = set()
        ranked: list[str] = []
        for match in TOKEN_RE.finditer(keyword_texts.lower()):
            token = match.group(0)
            if (
                len(token) < 4
                or token in self._stopwords
                or token in seen
                or token in _clean(title).lower()
            ):
                continue
            seen.add(token)
            ranked.append(token)
        # Cloze distractors draw from the document's own vocabulary: this
        # section's ranked tokens plus the other sections' tokens, so options
        # are short, plausible and same-genre (not whole-sentence blobs).
        keyword_pool = list(ranked)
        seen_pool = set(ranked)
        for text in distractor_texts or []:
            for match in TOKEN_RE.finditer(_clean(text).lower()):
                token = match.group(0)
                if len(token) >= 4 and token not in self._stopwords and token not in seen_pool:
                    seen_pool.add(token)
                    keyword_pool.append(token)
        items: list[QaDraft] = []
        for keyword in ranked:
            if len(items) >= count:
                break
            support = next((s for s in sentences if keyword in s.lower()), None)
            if support is None or len(support) < 25:
                continue
            question = f"What does the document say about {keyword} in {title}?"
            if len(items) % 2 == 1:
                # MCQ slot: prefer a cloze question (blanked keyword with short
                # options); fall back to a short_answer item when the section
                # offers no clean cloze - a 2-option MCQ is not a quiz.
                cloze = _cloze_mcq(support, keyword, keyword_pool, title)
                if cloze is not None:
                    items.append(cloze)
                    continue
                items.append(QaDraft(question=question, answer=_trim_answer(support)))
                continue
            items.append(QaDraft(question=question, answer=_trim_answer(support)))
        return items


def _trim_answer(sentence: str) -> str:
    """Trim a study answer to a readable display budget.

    Keeps the answer verbatim-grounded while cutting run-on sentences at a
    clause boundary near the budget, so study cards and quiz results stay
    readable instead of showing a 1200-character blob.
    """
    if len(sentence) <= _MAX_STUDY_ANSWER_CHARS:
        return sentence
    window = sentence[:_MAX_STUDY_ANSWER_CHARS]
    cut = max(window.rfind(". "), window.rfind("; "), window.rfind(", "))
    if cut > 40:
        return window[: cut + 1].strip()
    return window.rstrip() + "…"


def _cloze_window(sentence: str, keyword_offset: int, *, limit: int) -> str:
    """Cut a readable clause around a keyword from a long sentence.

    The window is widened on both sides of the keyword up to ``limit`` characters
    without splitting words, and clip points are moved to the nearest clause
    boundary (``; ``, ``: ``, ``, ``, `` — ``) so the stem reads as a phrase rather
    than an arbitrary slice. Ellipses mark a trimmed side.

    Args:
        sentence: The full sentence.
        keyword_offset: Character offset of the keyword inside ``sentence``.
        limit: Maximum window length in characters (including ellipses).

    Returns:
        The clause-sized window containing the keyword.
    """
    budget = max(limit, 60)
    half = budget // 2
    start = max(0, keyword_offset - half)
    end = min(len(sentence), start + budget)
    start = max(0, end - budget)

    # Prefer a clause boundary inside the window over a hard character cut.
    for delimiter in ("; ", ": ", ", ", " — ", " - "):
        position = sentence.rfind(delimiter, start, keyword_offset)
        if position != -1 and position + len(delimiter) > start:
            start = position + len(delimiter)
            break
    for delimiter in (". ", "; ", ": ", ", "):
        position = sentence.find(delimiter, keyword_offset, end)
        if position != -1:
            end = position + 1
            break

    window = sentence[start:end].strip()
    if start > 0:
        window = "… " + window
    if end < len(sentence):
        window = window + " …"
    return window


def _cloze_mcq(
    sentence: str, keyword: str, keyword_pool: list[str], title: str
) -> QaDraft | None:
    """Build a cloze-style MCQ from a section sentence.

    The sentence's keyword is blanked out and the options are short tokens
    from the same document's vocabulary - the classic fill-the-blank quiz
    format. Distractors are picked by length similarity (plausibility) and
    determinism, and the answer's position rotates deterministically.

    Args:
        sentence: The grounded sentence containing ``keyword``.
        keyword: The token to blank out.
        keyword_pool: Same-document vocabulary for the wrong options.
        title: The section title, named in the question stem.

    Returns:
        An MCQ :class:`QaDraft`, or None when the sentence is too long for a
        clean stem or fewer than three distinct distractors exist.
    """
    pattern = re.compile(re.escape(keyword), re.IGNORECASE)
    match = pattern.search(sentence)
    if match is None:
        return None
    # A long sentence still makes a good cloze question: take the clause around
    # the keyword instead of discarding it. Without this, documents written in
    # long sentences (most reports and statutes) produced no multiple-choice
    # items at all, so the quiz was unavailable for exactly the documents with
    # the most material.
    if len(sentence) > _CLOZE_SENTENCE_CHARS:
        sentence = _cloze_window(sentence, match.start(), limit=_CLOZE_SENTENCE_CHARS)
        match = pattern.search(sentence)
        if match is None:
            return None
    answer = match.group(0)
    stem = sentence[: match.start()] + "_____" + sentence[match.end() :]
    stem_lower = stem.casefold()
    # Distractors: same-document tokens closest in length to the answer,
    # casefold-distinct from it, absent from the stem (a distractor that
    # already appears in the sentence gives the answer away), and distinct
    # from each other.
    candidates = [
        token
        for token in keyword_pool
        if token.casefold() != answer.casefold()
        and token.casefold() not in stem_lower
    ]
    candidates.sort(key=lambda token: (abs(len(token) - len(answer)), token))
    distractors: list[str] = []
    seen: set[str] = set()
    for token in candidates:
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        distractors.append(token)
        if len(distractors) == MCQ_OPTION_COUNT - 1:
            options = (*distractors, answer)
            rotate = len(answer) % MCQ_OPTION_COUNT
            ordered = options[-rotate:] + options[:-rotate] if rotate else options
            return QaDraft(
                question=(
                    f'Fill the blank from "{title}": {stem}'
                ),
                answer=answer,
                question_type=MCQ_TYPE,
                options=ordered,
                answer_index=ordered.index(answer),
            )
    return None


class GeminiQaGenerator:
    """Gemini-backed generator (Google ``generateContent`` REST API).

    Uses strict-JSON prompting with one retry and defensive parsing: any
    malformed proposal is dropped rather than failing the ingest. The API key is
    resolved from settings (environment ``GEMINI_API_KEY``) at call time and is
    never logged or persisted.
    """

    def __init__(
        self,
        api_key: str,
        *,
        model: str = DEFAULT_GEMINI_MODEL,
        timeout_seconds: float = 60.0,
    ) -> None:
        """Bind the generator to a key and model.

        Args:
            api_key: Gemini API key (from settings/env only).
            model: Gemini model id (default ``gemini-2.5-flash``).
            timeout_seconds: Per-request timeout budget.
        """
        self._api_key = api_key
        self._model = model
        self._timeout = timeout_seconds

    def generate(
        self,
        title: str,
        text: str,
        count: int,
        distractor_texts: list[str] | None = None,
    ) -> list[QaDraft]:
        """Call Gemini once (one retry) and parse the JSON proposals.

        Args:
            title: Section title.
            text: Section body text (truncated to a provider-safe budget).
            count: Maximum items requested.
            distractor_texts: Other sections' sentences for wrong MCQ options.

        Returns:
            Up to ``count`` validated items; empty on any transport or parse
            failure (Q&A generation must never break ingest).
        """
        import httpx

        prompt = _PROMPT_TEMPLATE.format(
            title=_clean(title)[:200],
            text=_clean(text)[:_MAX_SECTION_CHARS],
            count=max(1, count),
            distractors="\n".join(_clean(d)[:300] for d in (distractor_texts or [])[:12])
            or "(none available - invent plausible-but-wrong paraphrases)",
        )
        url = _GEMINI_URL_TEMPLATE.format(model=self._model)
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
        }
        for attempt in (1, 2):
            try:
                response = httpx.post(
                    url,
                    json=body,
                    headers={"x-goog-api-key": self._api_key},
                    timeout=self._timeout,
                )
                response.raise_for_status()
                payload = response.json()
                candidates = payload.get("candidates") or []
                parts = (candidates[0].get("content", {}) if candidates else {}).get(
                    "parts", []
                )
                raw = " ".join(str(p.get("text", "")) for p in parts)
                return _parse_pairs(raw, count)
            except Exception:
                _logger.warning(
                    "Gemini Q&A generation attempt %d failed for section %r",
                    attempt,
                    title[:80],
                    exc_info=True,
                )
        return []


def _parse_pairs(raw: str, count: int) -> list[QaDraft]:
    """Parse a strict-JSON generator response into validated study items.

    Accepts both item shapes: ``{"question", "answer"}`` (short_answer,
    the legacy shape) and ``{"question", "options", "answer_index"}`` (mcq).
    Malformed entries are skipped silently.

    Args:
        raw: The model's text output (expected ``{"pairs": [...]}``).
        count: Maximum items to return.

    Returns:
        Up to ``count`` cleaned drafts.
    """
    try:
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return []
        data = json.loads(raw[start : end + 1])
        proposals = data.get("pairs")
        if not isinstance(proposals, list):
            return []
    except (ValueError, TypeError):
        return []
    items: list[QaDraft] = []
    for proposal in proposals:
        if not isinstance(proposal, dict) or len(items) >= count:
            break
        question = _clean(proposal.get("question", ""))
        if not question or len(question) > _MAX_QUESTION_CHARS:
            continue
        options_raw = proposal.get("options")
        if isinstance(options_raw, list) and options_raw:
            # MCQ shape.
            options = tuple(_clean(str(o)) for o in options_raw)
            answer_index = proposal.get("answer_index")
            if (
                len(options) != MCQ_OPTION_COUNT
                or not all(options)
                or len(set(o.casefold() for o in options)) != MCQ_OPTION_COUNT
                or not isinstance(answer_index, int)
                or not 0 <= answer_index < MCQ_OPTION_COUNT
            ):
                continue
            items.append(
                QaDraft(
                    question=question[:_MAX_QUESTION_CHARS],
                    answer=options[answer_index][:_MAX_ANSWER_CHARS],
                    question_type=MCQ_TYPE,
                    options=options,
                    answer_index=answer_index,
                )
            )
            continue
        # short_answer shape (also the legacy {"question", "answer"} shape).
        answer = _clean(proposal.get("answer", ""))
        if not answer or len(answer) < 10:
            continue
        items.append(
            QaDraft(
                question=question[:_MAX_QUESTION_CHARS],
                answer=answer[:_MAX_ANSWER_CHARS],
            )
        )
    return items


def qa_id_for(doc_id: str, question: str, section_id: str = "", ordinal: int = 0) -> str:
    """Derive the deterministic ``qa_<hex>`` id for a document + question.

    Deterministic so a re-ingest re-upserts the same Qdrant points (idempotent,
    mirroring the chunk ``chunk_id`` contract). The section id and the item's
    ordinal are part of the digest because real documents repeat their headings
    ("Key points", "Overview") in every chapter: without them the same question
    text generated in two sections collided on the primary key and the whole
    dataset insert failed, leaving the document with no study set and no quiz.

    Args:
        doc_id: Owning document id.
        question: The generated question text.
        section_id: Section the item came from (part of the identity).
        ordinal: Position of the item inside its section (part of the identity).

    Returns:
        A stable ``qa_``-prefixed id.
    """
    digest = uuid.uuid5(
        uuid.NAMESPACE_URL, f"qa:{doc_id}:{section_id}:{ordinal}:{question}"
    ).hex
    return f"qa_{digest}"


def qa_point(row: QaPairRow, vector: list[float]) -> dict[str, object]:
    """Build the Qdrant point dict for one Q&A pair.

    Args:
        row: The persisted pair.
        vector: Embedding of the QUESTION (the retrieval key).

    Returns:
        A point dict ``{id, vector, payload}`` whose payload carries the chunk
        contract keys plus ``kind="qa_pair"`` and ``answer``.
    """
    payload: dict[str, object] = {
        "chunk_id": row.qa_id,
        "kind": QA_POINT_KIND,
        "section_id": row.section_id,
        "doc_id": row.doc_id,
        "tenant_id": row.tenant_id,
        "page": row.page,
        "question": row.question,
        "answer": row.answer,
        "question_type": row.question_type,
        "text": f"Q: {row.question}\nA: {row.answer}",
    }
    if row.question_type == MCQ_TYPE and row.options is not None:
        payload["options"] = list(row.options)
        payload["answer_index"] = row.answer_index
    return {
        "id": row.qa_id,
        "vector": vector,
        "payload": payload,
    }


def build_qa_dataset(
    *,
    doc_id: str,
    tenant_id: str,
    sections: list[tuple[str, str, int, str]],
    generator: QaGenerator,
    embedder: QaEmbedder,
    vector_store: QaVectorStore,
    qa_store: QaPairStore | None,
    pairs_per_section: int = DEFAULT_QA_PER_SECTION,
) -> int:
    """Generate, embed and persist the Q&A dataset for one document.

    Args:
        doc_id: Owning document id.
        tenant_id: Owning tenant.
        sections: ``(section_id, title, page_start, text)`` per section.
        generator: The selected ``QaGenerator`` adapter.
        embedder: The document embedder (same vector space as chunks, ADR-6).
        vector_store: Qdrant-facing port for the QA points.
        qa_store: Optional durable pair store; when None pairs live only in the
            vector store.
        pairs_per_section: Maximum pairs per section.

    Returns:
        The number of pairs actually generated and upserted. Any failure is
        contained: Q&A generation is an enrichment, never an ingest breaker.
    """
    rows: list[QaPairRow] = []
    seen_questions: set[str] = set()
    cleaned = [(sid, t, p, txt) for sid, t, p, txt in sections if txt and txt.strip()]
    for _position, (section_id, title, page, text) in enumerate(cleaned):
        # Other sections' texts feed the MCQ distractor pool: a wrong option
        # drawn from the SAME document is far more discriminating than noise.
        distractors = [other for sid, _t, _p, other in cleaned if sid != section_id]
        try:
            proposals = generator.generate(title, text, pairs_per_section, distractors)
        except Exception:
            _logger.warning(
                "Q&A generator raised for doc_id=%s section=%s; skipping section",
                doc_id,
                section_id,
                exc_info=True,
            )
            continue
        for ordinal, draft in enumerate(proposals):
            # The same question text can be generated twice (repeated headings,
            # repeated boilerplate paragraphs). One copy is enough for a study
            # set, and de-duplicating keeps the ids unique and the quiz varied.
            fingerprint = " ".join(draft.question.lower().split())
            if fingerprint in seen_questions:
                continue
            seen_questions.add(fingerprint)
            rows.append(
                QaPairRow(
                    qa_id=qa_id_for(doc_id, draft.question, section_id, ordinal),
                    doc_id=doc_id,
                    tenant_id=tenant_id,
                    section_id=section_id,
                    page=page,
                    question=draft.question,
                    answer=draft.answer,
                    question_type=draft.question_type,
                    options=draft.options,
                    answer_index=draft.answer_index,
                )
            )
    if not rows:
        return 0
    try:
        vectors = embedder.embed([row.question for row in rows])
        points = [qa_point(row, vector) for row, vector in zip(rows, vectors, strict=True)]
        vector_store.upsert_points(points)
    except Exception:
        # The chunk upsert already succeeded; a QA-point failure must not
        # fail the ingest. The dataset is regenerated on the next re-ingest.
        _logger.warning(
            "Q&A vector upsert failed for doc_id=%s; dataset skipped this round",
            doc_id,
            exc_info=True,
        )
        return 0
    if qa_store is not None:
        try:
            qa_store.replace_qa_pairs(tenant_id, doc_id, rows)
        except Exception:
            _logger.warning(
                "Q&A pair persistence failed for doc_id=%s; vectors remain",
                doc_id,
                exc_info=True,
            )
    _logger.info(
        "Q&A dataset generated for doc_id=%s: %d pair(s) across %d section(s)",
        doc_id,
        len(rows),
        len(sections),
    )
    return len(rows)


def select_qa_generator(provider: str, api_key: str | None, model: str) -> QaGenerator | None:
    """Resolve the configured generator from settings values.

    Args:
        provider: ``auto`` (Gemini when a key exists, offline otherwise),
            ``gemini`` (requires a key), ``offline``, or ``off``/``none``.
        api_key: ``GEMINI_API_KEY`` value (may be None).
        model: Gemini model id.

    Returns:
        A generator instance, or None when Q&A generation is disabled or the
        Gemini provider was selected without a key (logged, not raised).
    """
    normalized = provider.strip().lower()
    if normalized in {"off", "none", "disabled"}:
        return None
    if normalized == "gemini":
        if not api_key:
            _logger.warning("QA_GENERATOR_PROVIDER=gemini but GEMINI_API_KEY is unset")
            return None
        return GeminiQaGenerator(api_key, model=model)
    if normalized == "offline":
        return OfflineQaGenerator()
    # auto: use the hosted generator when a key is configured, else offline.
    if api_key:
        return GeminiQaGenerator(api_key, model=model)
    return OfflineQaGenerator()
