"""Model-provider abstraction (ADR-0005).

One narrow interface per capability, several interchangeable implementations, and
one registry that builds them from settings. Adding a vendor is a new class, not a
new call site.

Modules:
    base:      the protocols and the usage/cost value objects.
    openai_compat: one chat adapter that also serves DeepSeek, vLLM, Ollama and
               OpenRouter (everything speaking the OpenAI chat-completions wire
               format) for both routing and generation.
    pricing:   token counts -> USD using ``config/model_prices.yaml``.
    registry:  settings -> concrete provider instances (the only place that
               knows about vendor names on the process boundary).

The router and generation adapters that already existed (``router/llm.py``,
``backend/app/adapters/generation.py``) are unchanged in behaviour; the registry
selects between them and the new OpenAI-compatible adapter.
"""

from __future__ import annotations

from backend.app.providers.base import LLMReply, ProviderError, TokenUsage, UsageSink
from backend.app.providers.pricing import Cost, PriceTable, get_price_table
from backend.app.providers.registry import ProviderBundle, build_providers

__all__ = [
    "Cost",
    "LLMReply",
    "PriceTable",
    "ProviderBundle",
    "ProviderError",
    "TokenUsage",
    "UsageSink",
    "build_providers",
    "get_price_table",
]
