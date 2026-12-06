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

import hashlib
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

_MAX_ANSWER_CHARS = 1200
"""Answer length ceiling; longer answers are truncated to this budget."""

_MAX_SECTION_CHARS = 6000
"""Section text truncation before it is sent to the generator provider."""

_PROMPT_TEMPLATE = """You create study question/answer pairs from one section of a document.

Section title: {title}
Section text:
\"\"\"
{text}
\"\"\"

Write {count} distinct question/answer pairs that a reader of THIS section could ask
and that the section text alone answers completely. Rules:
- Questions must be self-contained (no "this section", no page references).
- Answers must be grounded ONLY in the section text, 1-3 sentences.
- Vary the phrasing: definition, detail, and application style questions.
- Respond with STRICT JSON only: {{"pairs": [{{"question": "...", "answer": "..."}}, ...]}}
"""


@dataclass(frozen=True)
class QaPairRow:
    """One generated question/answer pair destined for the ``qa_pairs`` table.

    Attributes:
        qa_id: Deterministic id (``qa_<hex>``) derived from doc + question, so a
            re-ingest re-upserts the same Qdrant points idempotently.
        doc_id: Owning document.
        tenant_id: Owning tenant (IDOR isolation key).
        section_id: Section the pair was generated from (routing/citation key).
        page: One-based page the section starts on.
        question: The generated, self-contained question.
        answer: The generated, section-grounded answer.
    """

    qa_id: str
    doc_id: str
    tenant_id: str
    section_id: str
    page: int
    question: str
    answer: str


@runtime_checkable
class QaGenerator(Protocol):
    """Port for per-section question/answer generation."""

    def generate(self, title: str, text: str, count: int) -> list[tuple[str, str]]:
        """Propose up to ``count`` (question, answer) pairs for one section."""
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

    def generate(self, title: str, text: str, count: int) -> list[tuple[str, str]]:
        """Propose up to ``count`` keyword-grounded pairs for one section.

        Args:
            title: Section title (used to name the subject in each question).
            text: Section body text.
            count: Maximum pairs to return.

        Returns:
            Up to ``count`` (question, answer) tuples; empty when the text is too
            short to ground a question.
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
        pairs: list[tuple[str, str]] = []
        for keyword in ranked:
            if len(pairs) >= count:
                break
            support = next((s for s in sentences if keyword in s.lower()), None)
            if support is None or len(support) < 25:
                continue
            answer = support if len(support) <= _MAX_ANSWER_CHARS else support[:_MAX_ANSWER_CHARS]
            pairs.append(
                (
                    f"What does the document say about {keyword} in {title}?",
                    answer,
                )
            )
        return pairs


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

    def generate(self, title: str, text: str, count: int) -> list[tuple[str, str]]:
        """Call Gemini once (one retry) and parse the JSON proposals.

        Args:
            title: Section title.
            text: Section body text (truncated to a provider-safe budget).
            count: Maximum pairs requested.

        Returns:
            Up to ``count`` validated (question, answer) tuples; empty on any
            transport or parse failure (Q&A generation must never break ingest).
        """
        import httpx

        prompt = _PROMPT_TEMPLATE.format(
            title=_clean(title)[:200],
            text=_clean(text)[:_MAX_SECTION_CHARS],
            count=max(1, count),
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


def _parse_pairs(raw: str, count: int) -> list[tuple[str, str]]:
    """Parse a strict-JSON generator response into validated pairs.

    Args:
        raw: The model's text output (expected ``{"pairs": [...]}``).
        count: Maximum pairs to return.

    Returns:
        Up to ``count`` cleaned (question, answer) tuples; malformed entries are
        skipped silently.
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
    pairs: list[tuple[str, str]] = []
    for item in proposals:
        if not isinstance(item, dict) or len(pairs) >= count:
            break
        question = _clean(item.get("question", ""))
        answer = _clean(item.get("answer", ""))
        if (
            not question
            or not answer
            or len(question) > _MAX_QUESTION_CHARS
            or len(answer) < 10
        ):
            continue
        pairs.append(
            (
                question[:_MAX_QUESTION_CHARS],
                answer[:_MAX_ANSWER_CHARS],
            )
        )
    return pairs


def qa_id_for(doc_id: str, question: str) -> str:
    """Derive the deterministic ``qa_<hex>`` id for a document + question.

    Deterministic so a re-ingest re-upserts the same Qdrant points (idempotent,
    mirroring the chunk ``chunk_id`` contract).

    Args:
        doc_id: Owning document id.
        question: The generated question text.

    Returns:
        A stable ``qa_``-prefixed id.
    """
    digest = uuid.uuid5(uuid.NAMESPACE_URL, f"qa:{doc_id}:{question}").hex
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
    return {
        "id": row.qa_id,
        "vector": vector,
        "payload": {
            "chunk_id": row.qa_id,
            "kind": QA_POINT_KIND,
            "section_id": row.section_id,
            "doc_id": row.doc_id,
            "tenant_id": row.tenant_id,
            "page": row.page,
            "question": row.question,
            "answer": row.answer,
            "text": f"Q: {row.question}\nA: {row.answer}",
        },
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
    for section_id, title, page, text in sections:
        if not text or not text.strip():
            continue
        try:
            proposals = generator.generate(title, text, pairs_per_section)
        except Exception:
            _logger.warning(
                "Q&A generator raised for doc_id=%s section=%s; skipping section",
                doc_id,
                section_id,
                exc_info=True,
            )
            continue
        for question, answer in proposals:
            rows.append(
                QaPairRow(
                    qa_id=qa_id_for(doc_id, question),
                    doc_id=doc_id,
                    tenant_id=tenant_id,
                    section_id=section_id,
                    page=page,
                    question=question,
                    answer=answer,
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


def content_hash_short(text: str) -> str:
    """Stable short hash used only for logging/debug correlation."""
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]  # noqa: S324 - non-crypto tag
