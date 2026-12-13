"""Choose a provider per role, so several keys can share one benchmark run.

Routing and answering have very different token profiles: a router prompt carries the
whole TOC digest (measured on the dev split: median 2.3k tokens, worst case 427k), while
a generation prompt carries only the routed sections (~6k). A single free tier rarely
fits both, and that is what killed the first real-model attempt (Groq free: 8k tokens per
minute per model, so a 25k-token TOC prompt is refused outright).

So the benchmark can pin each role separately::

    ROUTER_BASE_URL / ROUTER_API_KEY / ROUTER_MODEL
    GENERATION_BASE_URL / GENERATION_API_KEY / GENERATION_MODEL
    FAITHFULNESS_JUDGE_BASE_URL / FAITHFULNESS_JUDGE_API_KEY / FAITHFULNESS_JUDGE_MODEL

Any role that leaves its ``*_BASE_URL``/``*_API_KEY`` unset falls back to the shared
``OPENAI_COMPAT_BASE_URL``/``OPENAI_COMPAT_API_KEY``, so yesterday's single-key
configuration keeps working unchanged.

This lives in the benchmark, not in ``backend/app/providers``: the shipped API resolves
one provider per deployment, and the benchmark must not quietly measure a different
wiring than the product ships. The report records one triple per role so a pooled run
cannot be mistaken for a single-provider run.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

__all__ = ["RoleConfig", "build_role_llm", "role_config", "triple_from_env"]

_SHARED_BASE = "OPENAI_COMPAT_BASE_URL"
_SHARED_KEY = "OPENAI_COMPAT_API_KEY"  # pragma: allowlist secret - a variable name

ROLES: tuple[str, ...] = ("router", "generation", "judge")
"""Roles that can be pinned to a different endpoint/key."""


@dataclass(frozen=True)
class RoleConfig:
    """The endpoint, credential and model one role uses.

    Attributes:
        role: ``router``, ``generation`` or ``judge``.
        base_url: OpenAI-compatible base URL.
        api_key: Bearer token (never logged).
        model: Model id.
        source: ``role`` when pinned by ``<ROLE>_*``, ``shared`` when inherited from
            ``OPENAI_COMPAT_*``.
    """

    role: str
    base_url: str
    api_key: str
    model: str
    source: str

    def describe(self) -> dict[str, str]:
        """Return a credential-free description for the report.

        Returns:
            Role, base_url, model and where the endpoint came from. No key.
        """
        return {
            "role": self.role,
            "base_url": self.base_url,
            "model": self.model,
            "credential_source": self.source,
        }


def _read(role: str, suffix: str, default_env: str) -> tuple[str, str]:
    """Read a role-specific variable, falling back to the shared one.

    Args:
        role: Role name (upper-cased for the variable name).
        suffix: ``BASE_URL``, ``API_KEY`` or ``MODEL``.
        default_env: The shared variable name to fall back to.

    Returns:
        ``(value, source)`` where source is ``role`` or ``shared`` or ``unset``.
    """
    specific = os.environ.get(f"{role.upper()}_{suffix}", "").strip()
    if specific:
        return specific, "role"
    shared = os.environ.get(default_env, "").strip()
    return (shared, "shared") if shared else ("", "unset")


def role_config(role: str) -> RoleConfig:
    """Resolve the endpoint, key and model for one role.

    Args:
        role: ``router``, ``generation`` or ``judge``.

    Returns:
        The resolved configuration. ``base_url``/``api_key`` are empty when neither the
        role-specific nor the shared variable is set.
    """
    base_url, base_source = _read(role, "BASE_URL", _SHARED_BASE)
    api_key, key_source = _read(role, "API_KEY", _SHARED_KEY)
    model = (
        os.environ.get(f"{role.upper()}_MODEL", "").strip()
        or os.environ.get(f"{role.upper()}_MODEL_ID", "").strip()
    )
    if not model and role == "router":
        model = os.environ.get("ROUTER_MODEL", "").strip()
    if not model and role == "generation":
        model = os.environ.get("GENERATION_MODEL", "").strip()
    if not model and role == "judge":
        model = os.environ.get("FAITHFULNESS_JUDGE_MODEL", "").strip()
    source = "role" if {base_source, key_source} == {"role"} else (
        "shared" if base_source == "shared" and key_source == "shared" else "mixed"
    )
    return RoleConfig(
        role=role,
        base_url=base_url,
        api_key=api_key,
        model=model,
        source=source,
    )


def build_role_llm(
    role: str,
    *,
    max_tokens: int | None = None,
    temperature: float = 0.0,
    timeout_seconds: float = 60.0,
) -> Any:
    """Build an OpenAI-compatible client for one role.

    Args:
        role: ``router``, ``generation`` or ``judge``.
        max_tokens: Output ceiling (role default when omitted).
        temperature: Sampling temperature.
        timeout_seconds: Per-request timeout.

    Returns:
        An ``OpenAICompatChatLLM`` bound to that role's endpoint and key.

    Raises:
        ProviderError: When the role has no base URL or key configured.
    """
    from backend.app.providers.base import ProviderError
    from backend.app.providers.openai_compat import OpenAICompatChatLLM

    config = role_config(role)
    if not config.base_url or not config.api_key:
        raise ProviderError(
            f"role {role!r} has no endpoint: set {role.upper()}_BASE_URL/"
            f"{role.upper()}_API_KEY or {_SHARED_BASE}/{_SHARED_KEY}",
            provider="openai_compat",
        )
    if not config.model:
        raise ProviderError(
            f"role {role!r} has no model: set {role.upper()}_MODEL",
            provider="openai_compat",
        )
    ceiling = max_tokens or (1024 if role == "router" else 1200)
    return OpenAICompatChatLLM(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        max_tokens=ceiling,
        temperature=temperature,
        timeout_seconds=timeout_seconds,
    )


def triple_from_env() -> dict[str, Any]:
    """Return the per-role provider triple for the report.

    Returns:
        ``{"roles": {role: {...}}, "pooled": bool}``; no credential material.
    """
    roles = {role: role_config(role).describe() for role in ROLES}
    endpoints = {role["base_url"] for role in roles.values() if role["base_url"]}
    return {"roles": roles, "pooled": len(endpoints) > 1}
