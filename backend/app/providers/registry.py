"""Settings -> concrete providers. The only place that names vendors.

Keeping the switch here (rather than at each call site) is what makes "change
provider with one env var" true, and it is where the *policy* lives: which model
each plan tier gets, and which providers are acceptable for a tenant that must not
send documents to a third party (Phase 6.3).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any

from backend.app.providers.base import ProviderError
from backend.app.providers.openai_compat import OpenAICompatChatLLM
from backend.app.providers.pricing import PriceTable, get_price_table

__all__ = ["ProviderBundle", "build_providers", "available_router_providers"]

_log = logging.getLogger(__name__)

OFFLINE = "offline"
ANTHROPIC = "anthropic"
OPENAI_COMPAT = "openai_compat"

PROVIDER_ALIASES = {
    "offline": OFFLINE,
    "deterministic": OFFLINE,
    "local": OFFLINE,
    "anthropic": ANTHROPIC,
    "claude": ANTHROPIC,
    "openai_compat": OPENAI_COMPAT,
    "openai-compat": OPENAI_COMPAT,
    "openai": OPENAI_COMPAT,
    "deepseek": OPENAI_COMPAT,
    "self_hosted": OPENAI_COMPAT,
}


def available_router_providers() -> list[str]:
    """Return the provider names this process can actually build.

    Returns:
        A sorted list of canonical names; ``offline`` is always available.
    """
    providers = [OFFLINE]
    try:
        import anthropic  # noqa: F401

        providers.append(ANTHROPIC)
    except ImportError:  # pragma: no cover - dependency is declared
        pass
    try:
        import openai  # noqa: F401

        providers.append(OPENAI_COMPAT)
    except ImportError:  # pragma: no cover - dependency is declared
        pass
    return sorted(providers)


@dataclass
class ProviderBundle:
    """The providers resolved for one process (or one tenant override).

    Attributes:
        router: Routing LLM (implements the ``RouterLLM`` protocol).
        generation: Answer generator (``stream_answer``).
        router_name: Canonical provider name actually used.
        generation_name: Canonical provider name actually used.
        prices: Price table used for cost accounting.
    """

    router: Any
    generation: Any
    router_name: str
    generation_name: str
    prices: PriceTable

    def describe(self) -> dict[str, str]:
        """Return a small dict for logs/traces (never includes tokens or keys)."""
        return {
            "router_provider": self.router_name,
            "generation_provider": self.generation_name,
            "router_model": str(getattr(self.router, "_model", "deterministic")),
            "generation_model": str(getattr(self.generation, "_model", "extractive")),
            "price_version": self.prices.version,
        }


def _canonical(provider: str) -> str:
    """Map a provider alias to its canonical name.

    Args:
        provider: Raw provider name from settings/env.

    Returns:
        A canonical name; unknown values fall back to ``offline`` with a warning.
    """
    canonical = PROVIDER_ALIASES.get(provider.strip().lower())
    if canonical is None:
        _log.warning("unknown LLM provider %r; using the offline providers", provider)
        return OFFLINE
    return canonical


def build_router(provider: str) -> Any:
    """Build a routing LLM for ``provider``.

    Args:
        provider: Canonical or alias provider name.

    Returns:
        An object implementing ``complete(system, messages) -> str``.
    """
    canonical = _canonical(provider)
    if canonical == OFFLINE:
        from router.local_llm import HeuristicRouterLLM

        return HeuristicRouterLLM()
    if canonical == ANTHROPIC:
        from router.llm import ClaudeHaikuRouterLLM

        return ClaudeHaikuRouterLLM()
    return OpenAICompatChatLLM.router()


def build_generation(provider: str) -> Any:
    """Build an answer generator for ``provider``.

    Args:
        provider: Canonical or alias provider name.

    Returns:
        An object implementing ``stream_answer(query, sections)``.
    """
    canonical = _canonical(provider)
    if canonical == OFFLINE:
        from backend.app.adapters.generation import ExtractiveGenerationLLM
        from backend.app.settings import get_settings

        return ExtractiveGenerationLLM(
            min_query_coverage=get_settings().extractive_min_query_coverage
        )
    if canonical == ANTHROPIC:
        from backend.app.adapters.generation import ClaudeGenerationLLM

        return ClaudeGenerationLLM()
    return OpenAICompatChatLLM.generator()


def build_providers(
    *,
    llm_provider: str | None = None,
    generation_model: str | None = None,
    price_table_path: str | None = None,
) -> ProviderBundle:
    """Resolve the provider bundle from settings/environment.

    Individually overridable so a plan tier or tenant can pin a different generator
    without touching the router (the cost lever from UNIT_ECONOMICS).

    Args:
        llm_provider: Overrides ``LLM_PROVIDER``.
        generation_model: Overrides ``GENERATION_MODEL`` (set into the environment
            so the Anthropic adapter picks it up too).
        price_table_path: Overrides the price table path.

    Returns:
        A :class:`ProviderBundle`.

    Raises:
        ProviderError: When a hosted provider is requested without credentials.
    """
    provider = _canonical(llm_provider or os.environ.get("LLM_PROVIDER", "anthropic"))
    if generation_model:
        os.environ["GENERATION_MODEL"] = generation_model
    if provider == OPENAI_COMPAT and not os.environ.get("OPENAI_COMPAT_API_KEY"):
        if os.environ.get("LLM_PROVIDER", "").lower() not in {
            "offline",
            "deterministic",
            "local",
        }:
            raise ProviderError(
                "LLM_PROVIDER=openai_compat requires OPENAI_COMPAT_API_KEY",
                provider=OPENAI_COMPAT,
            )
    if provider == ANTHROPIC and not os.environ.get("ANTHROPIC_API_KEY"):
        if os.environ.get("LLM_PROVIDER", "").lower() not in {
            "offline",
            "deterministic",
            "local",
        }:
            raise ProviderError(
                "LLM_PROVIDER=anthropic requires ANTHROPIC_API_KEY",
                provider=ANTHROPIC,
            )
    prices = (
        get_price_table(__import__("pathlib").Path(price_table_path))
        if price_table_path
        else get_price_table()
    )
    return ProviderBundle(
        router=build_router(provider),
        generation=build_generation(provider),
        router_name=provider,
        generation_name=provider,
        prices=prices,
    )
