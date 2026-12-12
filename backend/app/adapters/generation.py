"""GenerationLLM adapter: streaming answer synthesis via Anthropic Claude.

Implements the backend :class:`GenerationLLM` Protocol (FIX-C-03) used by the SSE
``/v1/answer`` path. ``stream_answer`` yields answer token fragments synthesized
from the routed sections by Claude (Opus 4.8). The async Anthropic client is
constructed lazily on first use and the API key is resolved from the environment
by the SDK - it is never accepted as a constructor literal (no hardcoded secret).
Because construction is lazy, importing this module and wiring the provider never
requires credentials; the adapter only contacts Anthropic when a stream is
actually requested with a key present.

The router decides scope; this adapter only synthesizes prose over the routed
section titles/pages and never performs routing or retrieval. Answer streaming
uses the SDK's ``messages.stream`` helper so long answers do not hit request
timeouts.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import re
from collections.abc import AsyncIterator

from backend.app.api.interfaces import DependencyUnavailable, RoutedSection
from backend.app.settings import get_settings
from ingestion.tokenization import TOKEN_RE

_logger = logging.getLogger(__name__)

_OFFLINE_STOPWORDS = frozenset(
    """a an and are as at be by can could do does for from has have how i if in into
    is it its may me must no not of on or our should so than that the their them then
    there these they this those to was we were what when where which who why will with
    would you your""".split()
)
"""Stopwords removed before lexical scoring in the offline generator."""

DEFAULT_GENERATION_MODEL = os.environ.get("GENERATION_MODEL", "claude-opus-4-8")
"""Answer-synthesis model id (overridable via the GENERATION_MODEL env var)."""

DEFAULT_STREAM_TIMEOUT = 300.0
"""Total timeout in seconds for a streaming answer generation call."""

_THINKING_CAPABLE_MODELS = (
    "claude-3-7",
    "claude-opus-4",
    "claude-sonnet-4",
    "claude-haiku-4",
    "claude-fable",
)
"""Model id prefixes that support extended thinking (budget_tokens parameter)."""


def _default_max_tokens() -> int:
    """Return the configured max-tokens ceiling, falling back to 16 000.

    Returns:
        The generation_max_tokens value from settings, or 16 000 on error.
    """
    try:
        return get_settings().generation_max_tokens
    except Exception:
        _logger.warning(
            "Failed to read generation_max_tokens from settings; using fallback",
            exc_info=True,
        )
        return 16000


def _default_thinking_budget() -> int:
    """Return the configured thinking-budget token count, falling back to 5 000.

    Returns:
        The generation_thinking_budget_tokens value from settings, or 5 000 on error.
    """
    try:
        return get_settings().generation_thinking_budget_tokens
    except Exception:
        _logger.warning(
            "Failed to read generation_thinking_budget_tokens from settings; using fallback",
            exc_info=True,
        )
        return 5000


_SYSTEM_PROMPT = (
    "You are a retrieval-augmented answer assistant. Answer the user's question "
    "using only the routed document sections provided as context. Cite section "
    "titles where relevant and do not fabricate facts beyond the supplied scope."
)


def _build_context(sections: list[RoutedSection]) -> str:
    """Render the routed sections (and their retrieved evidence) as model context.

    Args:
        sections: The router-selected sections; ``context`` carries the passage
            text retrieved inside each section's scope (FR-006).

    Returns:
        A newline-delimited context string; a sentinel when no section routed.
    """
    if not sections:
        return "(No section met the routing threshold; answer from general scope.)"
    blocks: list[str] = []
    for section in sections:
        body = (section.context or "").strip()
        header = f"- {section.title} (pages {section.page_start}-{section.page_end})"
        blocks.append(f"{header}\n{body}" if body else header)
    return "\n\n".join(blocks)


class ClaudeGenerationLLM:
    """Anthropic Claude streaming adapter for answer synthesis (FIX-C-03).

    Wraps the async Anthropic client. The model id defaults to Claude Opus 4.8
    (overridable via ``GENERATION_MODEL`` or the ``model`` argument). The client is
    built lazily and resolves its key from the environment, so the provider can be
    wired without credentials and only runs live when a key is present.
    """

    def __init__(
        self,
        model: str = DEFAULT_GENERATION_MODEL,
        max_tokens: int | None = None,
        thinking_budget_tokens: int | None = None,
        client: object | None = None,
    ) -> None:
        """Initialize the adapter.

        Args:
            model: Generation model id (defaults to Claude Opus 4.8).
            max_tokens: Output token ceiling for the synthesized answer. When
                omitted, the value is read from settings (GENERATION_MAX_TOKENS).
            thinking_budget_tokens: Extended-thinking budget in tokens passed to
                the Anthropic ``thinking`` parameter. When omitted, read from
                settings (GENERATION_THINKING_BUDGET_TOKENS).
            client: Optional pre-built ``anthropic.AsyncAnthropic`` instance. When
                omitted, one is constructed lazily on first use so importing this
                module never requires credentials.
        """
        self._model = model
        self._max_tokens = max_tokens if max_tokens is not None else _default_max_tokens()
        self._thinking_budget_tokens = (
            thinking_budget_tokens
            if thinking_budget_tokens is not None
            else _default_thinking_budget()
        )
        if self._thinking_budget_tokens >= self._max_tokens:
            self._thinking_budget_tokens = max(1000, self._max_tokens - 1000)
        self._client = client
        self._client_lock = asyncio.Lock()

    async def _ensure_client(self) -> object:
        """Lazily construct the async Anthropic client (env-resolved credentials).

        Uses a double-checked lock so concurrent first requests do not race to
        build multiple client instances.

        Returns:
            The async Anthropic client instance.

        Raises:
            DependencyUnavailable: When the ``anthropic`` package is not installed
                (surfaced as a mid-stream SSE error / 503 per the answer contract).
        """
        if self._client is None:
            async with self._client_lock:
                if self._client is None:
                    try:
                        import anthropic
                    except ImportError as exc:
                        raise DependencyUnavailable(
                            "anthropic package is required for answer generation"
                        ) from exc
                    self._client = anthropic.AsyncAnthropic(max_retries=0)
        return self._client

    async def stream_answer(
        self,
        query: str,
        sections: list[RoutedSection],
    ) -> AsyncIterator[str]:
        """Yield answer token fragments synthesized over the routed sections.

        Args:
            query: The user's question.
            sections: The router-selected sections that scope the answer.

        Yields:
            Answer text fragments as they stream from Claude.

        Raises:
            DependencyUnavailable: When the generation client cannot be built or
                when the Anthropic API is unreachable / returns an auth or rate-limit
                error.
        """
        try:
            client = await self._ensure_client()
        except DependencyUnavailable:
            raise
        except Exception as exc:
            raise DependencyUnavailable(
                f"Generation dependency error: {type(exc).__name__}"
            ) from exc
        context = _build_context(sections)
        user_message = (
            "<question>\n"
            f"{query}\n"
            "</question>\n\n"
            "<routed_sections>\n"
            f"{context}\n"
            "</routed_sections>\n\n"
            "Answer the question using only the information in the routed sections above."
        )
        stream_kwargs: dict[str, object] = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": _SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": user_message}],
            "timeout": DEFAULT_STREAM_TIMEOUT,
        }
        if any(self._model.startswith(prefix) for prefix in _THINKING_CAPABLE_MODELS):
            stream_kwargs["thinking"] = {
                "type": "enabled",
                "budget_tokens": self._thinking_budget_tokens,
            }
        try:
            async with client.messages.stream(  # type: ignore[attr-defined]
                **stream_kwargs
            ) as stream:
                async for text in stream.text_stream:
                    yield text
        except asyncio.CancelledError:
            raise
        except DependencyUnavailable:
            raise
        except Exception as exc:
            try:
                import anthropic as _anthropic
                if isinstance(
                    exc,
                    (
                        _anthropic.RateLimitError,
                        _anthropic.AuthenticationError,
                        _anthropic.APIConnectionError,
                        _anthropic.APIStatusError,
                    ),
                ):
                    raise DependencyUnavailable(
                        f"Anthropic API unavailable: {type(exc).__name__}"
                    ) from exc
            except ImportError:
                pass
            raise DependencyUnavailable(
                f"Generation dependency error: {type(exc).__name__}"
            ) from exc


class ExtractiveGenerationLLM:
    """Deterministic, fully-grounded answer synthesiser (offline mode).

    Implements the same :class:`GenerationLLM` Protocol as
    :class:`ClaudeGenerationLLM` but composes the answer from the retrieved
    evidence instead of calling a hosted model, so ``POST /v1/answer`` streams a
    real, citation-carrying answer with **no API key and no network**
    (``LLM_PROVIDER=offline``).

    Grounding rule: only sentences that occur in the retrieved section context are
    emitted, each tagged with the section title and page range it came from. When
    the request carries no retrieved context the adapter says so explicitly rather
    than inventing prose - the anti-hallucination behaviour the product promises.

    Sentences are scored against the query with IDF-weighted term overlap; the
    best few are emitted in descending score order, so the answer is extractive,
    attributable, and reproducible.
    """

    # Sentence boundaries across scripts: Latin .!?, Devanagari danda (।) and
    # double danda (॥), CJK ideographic full stop, fullwidth !?, and the Arabic
    # question mark. Without the danda a Hindi paragraph is ONE sentence and the
    # extractive scorer can only quote the whole block.
    _SENTENCE_RE = re.compile(r"(?<=[.!?।॥。！？؟])\s+")
    # Unicode-aware content tokens (any script) shared with the retrieval index,
    # so the extractive scorer weights Hindi/Arabic/CJK terms exactly like Latin
    # ones instead of producing zero overlap for non-Latin evidence.
    _WORD_RE = TOKEN_RE
    _MAX_SENTENCES = 6
    _TOKEN_DELAY_SECONDS = 0.0

    def __init__(
        self,
        max_sentences: int = _MAX_SENTENCES,
        min_query_coverage: float = 0.0,
    ) -> None:
        """Initialize the extractive generator.

        Args:
            max_sentences: Maximum evidence sentences to include in an answer.
            min_query_coverage: Fraction of the query's distinct content terms the
                chosen evidence must cover before an answer is asserted. ``0.0``
                (default) keeps the historical behaviour: any grounded sentence is
                enough. Raising it trades answer recall for abstention precision,
                which is the lever measured in
                ``docs/saas/evidence/01_quality`` for unanswerable questions.
        """
        self._max_sentences = max_sentences
        self._min_query_coverage = min_query_coverage

    @staticmethod
    def _terms(text: str) -> set[str]:
        """Return the content words of a text (lower-cased, stopword-filtered).

        Args:
            text: Any text.

        Returns:
            A set of content words.
        """
        return {
            word
            for word in ExtractiveGenerationLLM._WORD_RE.findall(text.lower())
            if word not in _OFFLINE_STOPWORDS
        }

    def _candidate_sentences(
        self, sections: list[RoutedSection]
    ) -> list[tuple[float, str, str, int, int]]:
        """Collect scored evidence sentences from the routed section contexts.

        Args:
            sections: Routed sections, each optionally carrying retrieved context.

        Returns:
            Tuples of ``(score, sentence, title, page_start, page_end)``.
        """
        candidates: list[tuple[float, str, str, int, int]] = []
        seen_sentences: set[str] = set()
        for section in sections:
            context = (section.context or "").strip()
            if not context:
                continue
            for raw in self._SENTENCE_RE.split(context):
                sentence = " ".join(raw.split())
                # Q&A-pair passages carry "Q: .../A: ..." markers; strip them so
                # the quoted evidence reads like document prose and the dedupe
                # below catches the chunk that carries the same fact.
                sentence = re.sub(r"^(?:[QA]):\s*", "", sentence, flags=re.IGNORECASE)
                if len(sentence) < 25:
                    continue
                # The same fact can arrive twice - once from a document chunk and
                # once from a generated Q&A pair covering it. Quoting it twice
                # reads like padding, so keep the first occurrence only.
                key = sentence.casefold()
                if key in seen_sentences:
                    continue
                seen_sentences.add(key)
                candidates.append(
                    (0.0, sentence, section.title, section.page_start, section.page_end)
                )
        return candidates

    async def stream_answer(
        self, query: str, sections: list[RoutedSection]
    ) -> AsyncIterator[str]:
        """Yield a grounded, cited answer in small fragments.

        Args:
            query: The user's question.
            sections: Router-selected sections, carrying retrieved context where
                targeted retrieval succeeded.

        Yields:
            Answer text fragments, in order, forming the complete answer.
        """
        query_terms = self._terms(query)
        candidates = self._candidate_sentences(sections)
        coverage_rejected = False
        if candidates and self._min_query_coverage > 0.0:
            covered: set[str] = set()
            for _, sentence, *_ in candidates:
                covered |= query_terms & self._terms(sentence)
            coverage = len(covered) / max(1, len(query_terms))
            if coverage < self._min_query_coverage:
                candidates = []
                coverage_rejected = True
        if candidates:
            document_frequency: dict[str, int] = {}
            for _, sentence, *_ in candidates:
                for term in self._terms(sentence):
                    document_frequency[term] = document_frequency.get(term, 0) + 1
            total = max(len(candidates), 1)

            def idf(term: str) -> float:
                """Inverse document frequency of a term over the evidence set."""
                return math.log((total + 1) / (document_frequency.get(term, 0) + 1)) + 1.0

            scored: list[tuple[float, str, str, int, int]] = []
            for _, sentence, title, page_start, page_end in candidates:
                overlap = query_terms & self._terms(sentence)
                score = sum(idf(term) for term in overlap)
                if title and (query_terms & self._terms(title)):
                    score += 1.0
                scored.append((score, sentence, title, page_start, page_end))
            scored.sort(key=lambda item: (-item[0], item[1]))
            ranked = [item for item in scored if item[0] > 0.0] or scored[:1]

            # Cover the routed sections before taking a second sentence from any one
            # of them. Picking purely by score returned four sentences from whichever
            # section repeated the question's wording most often, so an answer that
            # was routed correctly could still miss the fact: the sentence carrying
            # it lived in the second-best section. Round-robin by section fixes that
            # without weakening grounding - every sentence is still verbatim.
            by_section: dict[str, list[tuple[float, str, str, int, int]]] = {}
            for item in ranked:
                by_section.setdefault(item[2], []).append(item)
            chosen: list[tuple[float, str, str, int, int]] = []
            while len(chosen) < self._max_sentences and any(by_section.values()):
                for title in list(by_section):
                    bucket = by_section[title]
                    if not bucket:
                        continue
                    chosen.append(bucket.pop(0))
                    if len(chosen) >= self._max_sentences:
                        break
            chosen.sort(key=lambda item: -item[0])

            answer_parts = [
                "Based on the routed sections, the document states:",
            ]
            for _, sentence, title, page_start, page_end in chosen:
                answer_parts.append(f'"{sentence}" [{title}, pp. {page_start}-{page_end}]')
            answer_parts.append(
                "All statements above are extracted verbatim from the retrieved "
                "sections; no content outside the routed scope was used."
            )
        elif sections and coverage_rejected:
            answer_parts = [
                "The retrieved passages do not cover enough of the question to "
                "answer it confidently, so no answer is asserted rather than "
                "fabricating one.",
                "Try a more specific question about the routed sections.",
            ]
        elif sections:
            scope = "; ".join(
                f"{section.title} (pp. {section.page_start}-{section.page_end})"
                for section in sections
            )
            answer_parts = [
                "No passage text was available to ground an answer.",
                f"The router scoped this question to: {scope}.",
                "Retrieval returned no matching passages inside that scope, so no "
                "answer is asserted rather than fabricating one.",
            ]
        else:
            answer_parts = [
                "No section met the routing confidence threshold and no passage "
                "text was retrieved.",
                "Retrieval therefore did not run inside a section scope; use "
                "full-document retrieval for this question.",
            ]

        text = " ".join(answer_parts)
        for index in range(0, len(text), 24):
            yield text[index : index + 24]
