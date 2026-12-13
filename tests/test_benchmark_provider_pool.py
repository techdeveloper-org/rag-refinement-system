"""Pins role-wise provider selection and the `--modes` switch (Sprint 3, free-tier work).

One key rarely fits a whole benchmark run: the router prompt carries the whole TOC digest
(measured: median 2.3k tokens, worst 427k) while a generation prompt carries only the
routed sections. On a free tier that gap is the difference between "works" and
"HTTP 413". These tests pin the two levers that make a pooled free-tier run possible:

* ``benchmark/provider_pool.py`` — router / generation / judge can each point at their
  own endpoint and key, falling back to the shared ``OPENAI_COMPAT_*`` pair, and the
  report gets a credential-free description per role;
* ``--modes evidence`` — halves the request count (and the mode comparison is then
  reported as not measured, never as a silent pass).
"""

from __future__ import annotations

import pytest
from benchmark.provider_pool import build_role_llm, role_config, triple_from_env
from benchmark.runner import DEFAULT_MODES, parse_modes

KEY_VAR = "OPENAI_COMPAT_API_KEY"
BASE_VAR = "OPENAI_COMPAT_BASE_URL"
SHARED = {
    BASE_VAR: "https://shared.example/v1",
    KEY_VAR: "shared-token",
    "ROUTER_MODEL": "shared-router",
    "GENERATION_MODEL": "shared-generator",
}


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear every provider variable before a test sets its own."""
    for name in (
        "ROUTER_BASE_URL",
        "ROUTER_API_KEY",
        "ROUTER_MODEL",
        "GENERATION_BASE_URL",
        "GENERATION_API_KEY",
        "GENERATION_MODEL",
        "FAITHFULNESS_JUDGE_BASE_URL",
        "FAITHFULNESS_JUDGE_API_KEY",
        "FAITHFULNESS_JUDGE_MODEL",
        "OPENAI_COMPAT_BASE_URL",
        "OPENAI_COMPAT_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def test_roles_fall_back_to_the_shared_endpoint(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A single-key configuration keeps working unchanged."""
    for name, value in SHARED.items():
        monkeypatch.setenv(name, value)
    router = role_config("router")
    generation = role_config("generation")
    assert (router.base_url, router.model, router.source) == (
        "https://shared.example/v1",
        "shared-router",
        "shared",
    )
    assert (generation.model, generation.source) == ("shared-generator", "shared")


def test_a_role_can_be_pinned_to_its_own_endpoint(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The router can live on one free tier and the generator on another."""
    for name, value in SHARED.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ROUTER_BASE_URL", "https://router.example/v1")
    monkeypatch.setenv("ROUTER_API_KEY", "router-token")
    monkeypatch.setenv("ROUTER_MODEL", "router-model")
    router = role_config("router")
    generation = role_config("generation")
    assert router.base_url == "https://router.example/v1"
    assert router.source == "role"
    assert generation.base_url == "https://shared.example/v1"


def test_triple_never_leaks_a_credential(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """The report shows endpoints and models, never keys."""
    monkeypatch.setenv("ROUTER_BASE_URL", "https://router.example/v1")
    monkeypatch.setenv("ROUTER_API_KEY", "secret-router-token")
    monkeypatch.setenv("ROUTER_MODEL", "router-model")
    monkeypatch.setenv("GENERATION_BASE_URL", "https://gen.example/v1")
    monkeypatch.setenv("GENERATION_API_KEY", "secret-gen-token")
    monkeypatch.setenv("GENERATION_MODEL", "gen-model")
    triple = triple_from_env()
    assert "secret-router-token" not in str(triple)
    assert "secret-gen-token" not in str(triple)
    assert triple["pooled"] is True
    assert triple["roles"]["router"]["model"] == "router-model"


def test_pooled_is_false_for_one_endpoint(clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """A single endpoint is not reported as pooled."""
    for name, value in SHARED.items():
        monkeypatch.setenv(name, value)
    assert triple_from_env()["pooled"] is False


def test_build_role_llm_requires_an_endpoint(clean_env: None) -> None:
    """A missing endpoint fails with an actionable message, not a silent offline run."""
    from backend.app.providers.base import ProviderError

    with pytest.raises(ProviderError):
        build_role_llm("router")


def test_built_client_uses_the_role_endpoint(
    clean_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The adapter is constructed with the role's own base URL, key and model."""
    monkeypatch.setenv("ROUTER_BASE_URL", "https://router.example/v1")
    monkeypatch.setenv("ROUTER_API_KEY", "router-token")
    monkeypatch.setenv("ROUTER_MODEL", "router-model")
    client = build_role_llm("router")
    assert client._base_url == "https://router.example/v1"
    assert client._model == "router-model"


def test_parse_modes_defaults_and_selection() -> None:
    """`--modes evidence` selects one mode; unknown names are rejected."""
    assert parse_modes(None) == DEFAULT_MODES
    assert parse_modes("evidence") == ("evidence",)
    assert parse_modes("evidence,router_only") == ("evidence", "router_only")
    assert parse_modes("evidence,evidence") == ("evidence",)
    with pytest.raises(ValueError):
        parse_modes("evidance")
