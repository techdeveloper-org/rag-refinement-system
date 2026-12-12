"""Provider protocols and the usage/cost value objects.

The point of these types is that *every* model call reports how many tokens it
used and which model id produced it. Without that, per-request cost accounting
(and therefore any margin statement) is guesswork, which is exactly the G8 gap.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

__all__ = [
    "GenerationResult",
    "LLMReply",
    "ProviderError",
    "TokenUsage",
    "UsageSink",
    "GenerationLLMProtocol",
]


class ProviderError(RuntimeError):
    """A provider call failed in a way the caller must handle explicitly.

    Attributes:
        provider: Provider family (``anthropic``, ``openai_compat``, ...).
        retryable: True for timeouts/5xx/rate limits; False for 4xx auth errors.
        status: HTTP status when the SDK surfaced one.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        retryable: bool = False,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.retryable = retryable
        self.status = status


@dataclass(frozen=True)
class TokenUsage:
    """Token counts for one model call.

    Attributes:
        model: Model id that produced the call.
        input_tokens: Prompt tokens billed as input.
        output_tokens: Completion tokens billed as output.
        provider: Provider family name.
    """

    model: str
    input_tokens: int
    output_tokens: int
    provider: str = "unknown"

    @property
    def total(self) -> int:
        """Return input + output tokens."""
        return self.input_tokens + self.output_tokens

    def to_dict(self) -> dict[str, int | str]:
        """Return the JSON form (used in the usage ledger payload)."""
        return {
            "model": self.model,
            "provider": self.provider,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
        }


@dataclass(frozen=True)
class LLMReply:
    """A completed chat call: text plus the usage that produced it.

    Attributes:
        text: Raw model text (untrusted; callers parse/validate it).
        usage: Token usage for this call.
    """

    text: str
    usage: TokenUsage


@dataclass(frozen=True)
class GenerationResult:
    """A streamed generation's outcome after the stream is exhausted.

    Attributes:
        text: The full answer text.
        usage: Token usage for the whole stream.
        model: Model id.
    """

    text: str
    usage: TokenUsage
    model: str = ""


UsageSink = Callable[[TokenUsage, str], None]
"""Callback receiving ``(usage, purpose)`` where purpose is e.g. ``route``.

The API layer installs a sink bound to the current request so every provider call
lands in the usage ledger with the right request id (ADR-0009).
"""


@runtime_checkable
class GenerationLLMProtocol(Protocol):
    """Minimal generation surface the answer pipeline needs."""

    def stream_answer(
        self,
        query: str,
        sections: list[object],
    ) -> AsyncIterator[str]:
        """Yield answer fragments for the given retrieved sections."""
        ...


@dataclass
class CostAccumulator:
    """Accumulates token usage across one request for cost reporting.

    Attributes:
        usages: Every usage recorded during the request, in order.
        purposes: Parallel list of purpose labels (``route``/``answer``/...).
    """

    usages: list[TokenUsage] = field(default_factory=list)
    purposes: list[str] = field(default_factory=list)

    def add(self, usage: TokenUsage, purpose: str) -> None:
        """Record one call's usage."""
        self.usages.append(usage)
        self.purposes.append(purpose)

    @property
    def input_tokens(self) -> int:
        """Total input tokens across the request."""
        return sum(usage.input_tokens for usage in self.usages)

    @property
    def output_tokens(self) -> int:
        """Total output tokens across the request."""
        return sum(usage.output_tokens for usage in self.usages)
