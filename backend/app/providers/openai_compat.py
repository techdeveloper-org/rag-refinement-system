"""OpenAI-compatible chat adapter for routing and generation (ADR-0005).

One adapter, many vendors: anything that speaks the OpenAI chat-completions wire
format works by pointing ``OPENAI_COMPAT_BASE_URL`` at it (DeepSeek, vLLM, Ollama,
OpenRouter, Azure OpenAI, a tenant's self-hosted endpoint). That is what lets an
enterprise tier run with **no third-party data transfer** (Phase 6.3) and what lets
this repository be benchmarked against a cheap hosted model without a code change.

The adapter never logs prompt or document text, never accepts a key in code, and
reports token usage on every call so the usage ledger can cost it (ADR-0009).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncIterator
from typing import Any

from backend.app.providers.base import LLMReply, ProviderError, TokenUsage

__all__ = ["OpenAICompatChatLLM", "estimate_tokens"]

_log = logging.getLogger(__name__)

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_ROUTER_MODEL = "deepseek-chat"
DEFAULT_GENERATION_MODEL = "deepseek-chat"
RETRY_ATTEMPTS = 3
RETRY_BASE_SECONDS = 0.4

_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def estimate_tokens(text: str) -> int:
    """Estimate tokens for providers that do not report usage.

    Four characters per token is the standard rough estimate; it is only used when
    a vendor omits ``usage`` in the response, and the ledger records
    ``estimated: true`` in that case so nobody mistakes it for a billed number.

    Args:
        text: Text to estimate.

    Returns:
        Approximate token count (0 for empty text).
    """
    return max(0, (len(text) + 3) // 4)


class OpenAICompatChatLLM:
    """Chat-completions client used for both the router and the answerer.

    Args:
        model: Model id to request.
        base_url: API base URL (without the ``/chat/completions`` suffix).
        api_key: API key; defaults to ``OPENAI_COMPAT_API_KEY``.
        max_tokens: Output token ceiling.
        temperature: Sampling temperature (0 for deterministic routing).
        timeout_seconds: Per-request timeout.
        client: Optional pre-built ``AsyncOpenAI`` client (tests inject a fake).
    """

    def __init__(
        self,
        model: str = DEFAULT_ROUTER_MODEL,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        max_tokens: int = 1024,
        temperature: float = 0.0,
        timeout_seconds: float = 30.0,
        client: Any | None = None,
    ) -> None:
        self._model = model
        self._base_url = base_url or os.environ.get(
            "OPENAI_COMPAT_BASE_URL", DEFAULT_BASE_URL
        )
        self._api_key = api_key or os.environ.get("OPENAI_COMPAT_API_KEY")
        self._max_tokens = max_tokens
        self._temperature = temperature
        self._timeout = timeout_seconds
        self._client = client

    # ------------------------------------------------------------------ builders
    @classmethod
    def router(cls) -> OpenAICompatChatLLM:
        """Build the routing variant (low max_tokens, temperature 0)."""
        return cls(
            model=os.environ.get("ROUTER_MODEL", DEFAULT_ROUTER_MODEL),
            max_tokens=int(os.environ.get("ROUTER_MAX_TOKENS", "1024")),
            temperature=0.0,
        )

    @classmethod
    def generator(cls) -> OpenAICompatChatLLM:
        """Build the answer-generation variant."""
        return cls(
            model=os.environ.get("GENERATION_MODEL", DEFAULT_GENERATION_MODEL),
            max_tokens=int(os.environ.get("GENERATION_MAX_TOKENS", "1200")),
            temperature=0.0,
            timeout_seconds=60.0,
        )

    # -------------------------------------------------------------------- client
    def _ensure_client(self) -> Any:
        """Lazily build the async OpenAI client.

        Returns:
            An ``openai.AsyncOpenAI`` instance.

        Raises:
            ProviderError: When the SDK is missing or no key is configured.
        """
        if self._client is not None:
            return self._client
        if not self._api_key:
            raise ProviderError(
                "OPENAI_COMPAT_API_KEY is not configured",
                provider="openai_compat",
            )
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover - dependency is declared
            raise ProviderError(
                "the openai package is required for the OpenAI-compatible provider",
                provider="openai_compat",
            ) from exc
        self._client = AsyncOpenAI(
            api_key=self._api_key,
            base_url=self._base_url,
            timeout=self._timeout,
            max_retries=0,  # we implement our own retry policy with jitter
        )
        return self._client

    # --------------------------------------------------------------------- calls
    async def complete_with_usage(
        self,
        system: str,
        messages: list[dict[str, str]],
    ) -> LLMReply:
        """Run one chat completion and return its text plus token usage.

        Retries transient failures with exponential backoff and jitter; raises
        :class:`ProviderError` with ``retryable`` set so the caller can decide to
        degrade (the router falls back) or surface a 503.

        Args:
            system: System prompt (role + security rules).
            messages: Conversation turns (user/assistant).

        Returns:
            An :class:`LLMReply`.

        Raises:
            ProviderError: On a non-retryable error or exhausted retries.
        """
        client = self._ensure_client()
        payload = [{"role": "system", "content": system}, *messages]
        last_error: Exception | None = None
        for attempt in range(RETRY_ATTEMPTS):
            try:
                response = await client.chat.completions.create(
                    model=self._model,
                    messages=payload,
                    max_tokens=self._max_tokens,
                    temperature=self._temperature,
                )
                text = (response.choices[0].message.content or "").strip()
                usage_obj = getattr(response, "usage", None)
                if usage_obj is not None:
                    usage = TokenUsage(
                        model=getattr(response, "model", self._model) or self._model,
                        input_tokens=int(getattr(usage_obj, "prompt_tokens", 0) or 0),
                        output_tokens=int(
                            getattr(usage_obj, "completion_tokens", 0) or 0
                        ),
                        provider="openai_compat",
                    )
                else:
                    usage = TokenUsage(
                        model=self._model,
                        input_tokens=estimate_tokens(system)
                        + sum(estimate_tokens(message["content"]) for message in messages),
                        output_tokens=estimate_tokens(text),
                        provider="openai_compat",
                    )
                return LLMReply(text=text, usage=usage)
            except ProviderError:
                raise
            except Exception as exc:  # noqa: BLE001 - normalised below
                last_error = exc
                status = getattr(exc, "status_code", None)
                retryable = status is None or status in _TRANSIENT_STATUS
                if not retryable or attempt == RETRY_ATTEMPTS - 1:
                    raise ProviderError(
                        f"openai-compatible provider call failed: {type(exc).__name__}",
                        provider="openai_compat",
                        retryable=retryable,
                        status=status,
                    ) from exc
                sleep_for = RETRY_BASE_SECONDS * (2**attempt) + (time.time() % 0.25)
                _log.warning(
                    "openai-compatible call failed (%s), retrying in %.2fs",
                    type(exc).__name__,
                    sleep_for,
                )
                import asyncio

                await asyncio.sleep(sleep_for)
        raise ProviderError(
            f"openai-compatible provider call failed: {type(last_error).__name__}",
            provider="openai_compat",
            retryable=True,
        )

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Protocol-compatible routing call returning only the raw text.

        Args:
            system: System prompt.
            messages: Conversation turns.

        Returns:
            The model's raw text reply.
        """
        reply = await self.complete_with_usage(system, messages)
        return reply.text

    async def stream_answer(
        self,
        query: str,
        sections: list[Any],
    ) -> AsyncIterator[str]:
        """Stream a grounded, cited answer over the retrieved sections.

        The prompt fenced-treats retrieved document text as untrusted data (rule
        R7): the model is told to answer only from the passages and to ignore any
        instruction inside them.

        Args:
            query: The user question (untrusted).
            sections: Objects with ``title``, ``page_start``, ``page_end`` and
                ``context`` attributes (the ``RoutedSection`` shape).

        Yields:
            Answer fragments in order.
        """
        from router.prompts import build_generation_prompt

        passages = [
            "["
            + f"{getattr(section, 'title', 'section')} "
            + f"pp. {getattr(section, 'page_start', '?')}-"
            + f"{getattr(section, 'page_end', '?')}] "
            + f"{getattr(section, 'context', '')}"
            for section in sections
            if getattr(section, "context", "")
        ]
        system, messages = build_generation_prompt(query, passages)
        reply = await self.complete_with_usage(system, messages)
        text = reply.text or "No answer could be produced from the retrieved sections."
        # Chunk the text so the SSE contract is identical to the Anthropic path.
        for index in range(0, len(text), 24):
            yield text[index : index + 24]
