"""Tests for the provider abstraction, price table and cost accounting (Phase 2)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.providers import registry
from backend.app.providers.base import (
    CostAccumulator,
    LLMReply,
    ProviderError,
    TokenUsage,
)
from backend.app.providers.openai_compat import OpenAICompatChatLLM, estimate_tokens
from backend.app.providers.pricing import PriceTable, get_price_table, usd_to_micro


class TestTokenUsage:
    """Token accounting primitives."""

    def test_total_and_round_trip(self) -> None:
        usage = TokenUsage(
            model="m", input_tokens=10, output_tokens=5, provider="openai_compat"
        )
        assert usage.total == 15
        assert usage.to_dict() == {
            "model": "m",
            "provider": "openai_compat",
            "input_tokens": 10,
            "output_tokens": 5,
        }

    def test_accumulator_sums_across_purposes(self) -> None:
        acc = CostAccumulator()
        acc.add(TokenUsage(model="m", input_tokens=100, output_tokens=20), "route")
        acc.add(TokenUsage(model="m", input_tokens=50, output_tokens=10), "answer")
        assert acc.input_tokens == 150
        assert acc.output_tokens == 30
        assert acc.purposes == ["route", "answer"]
        assert len(acc.usages) == 2

    def test_reply_and_error_carry_context(self) -> None:
        reply = LLMReply(
            text="hi", usage=TokenUsage(model="m", input_tokens=1, output_tokens=2)
        )
        assert reply.text == "hi"
        assert reply.usage.model == "m"
        error = ProviderError("boom", retryable=True, status=503)
        assert error.retryable is True
        assert error.status == 503
        assert "boom" in str(error)


class TestPricing:
    """Integer money and the price table."""

    def test_usd_to_micro_rounds_half_up(self) -> None:
        assert usd_to_micro(0.0) == 0
        assert usd_to_micro(0.000001) == 1
        assert usd_to_micro(1.5) == 1_500_000

    def test_cost_is_integer_micro_usd(self) -> None:
        table = PriceTable({"m": {"input": 3.0, "output": 15.0}}, version="v1")
        cost = table.cost(TokenUsage(model="m", input_tokens=1000, output_tokens=100))
        # 1000 * 3/1M + 100 * 15/1M USD = 0.0045 USD = 4500 micro-USD
        assert cost.micro_usd == 4500
        assert cost.usd == pytest.approx(0.0045)
        assert cost.price_version == "v1"
        assert cost.to_dict()["cost_micro_usd"] == 4500

    def test_unknown_model_uses_the_conservative_default(self) -> None:
        table = PriceTable({}, default_input=15.0, default_output=75.0, version="v1")
        cost = table.cost(
            TokenUsage(model="mystery", input_tokens=1_000_000, output_tokens=0)
        )
        assert cost.micro_usd == 15_000_000

    def test_a_model_missing_one_field_falls_back_per_field(self) -> None:
        table = PriceTable({"m": {"input": 1.0}}, default_output=50.0)
        input_price, output_price = table.price_for("m")
        assert (input_price, output_price) == (1.0, 50.0)

    def test_models_property_is_a_shallow_copy_of_the_map(self) -> None:
        table = PriceTable({"m": {"input": 1.0, "output": 2.0}})
        exported = table.models
        exported["other"] = {"input": 0.0, "output": 0.0}
        assert "other" not in table.models

    def test_repo_price_table_loads_and_is_versioned(self) -> None:
        table = get_price_table()
        assert table.version
        assert "claude-3-haiku-20240307" in table.models

    def test_missing_file_and_broken_yaml_degrade_safely(self, tmp_path: Path) -> None:
        assert PriceTable.load(tmp_path / "nope.yaml").version == "defaults"

        broken = tmp_path / "prices.yaml"
        broken.write_text("models: not-a-mapping\n", encoding="utf-8")
        table = PriceTable.load(broken)
        assert table.models == {}

    def test_a_real_yaml_file_is_read(self, tmp_path: Path) -> None:
        path = tmp_path / "prices.yaml"
        path.write_text(
            "retrieved: '2026-02-01'\n"
            "models:\n  m:\n    input: 2.5\n    output: 10\n"
            "fallbacks:\n  _default_input: 9\n  _default_output: 11\n",
            encoding="utf-8",
        )
        table = PriceTable.load(path)
        assert table.version == "2026-02-01"
        assert table.price_for("m") == (2.5, 10.0)
        assert table.price_for("other") == (9.0, 11.0)


class TestRegistry:
    """Provider selection."""

    def test_alias_maps_to_canonical(self) -> None:
        assert registry._canonical("deepseek") == registry.OPENAI_COMPAT
        assert registry._canonical(" OFFline ") == registry.OFFLINE

    def test_unknown_provider_falls_back_to_offline(self) -> None:
        assert registry._canonical("wat") == registry.OFFLINE

    def test_build_offline_router_and_generation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("LLM_PROVIDER", registry.OFFLINE)
        bundle = registry.build_providers(llm_provider=registry.OFFLINE)
        assert bundle.router_name == registry.OFFLINE
        described = bundle.describe()
        assert described["generation_provider"] == registry.OFFLINE
        assert "price_version" in described
        assert "api_key" not in json.dumps(described).lower()

    def test_available_providers_is_sorted_and_contains_offline(self) -> None:
        providers = registry.available_router_providers()
        assert providers == sorted(providers)
        assert registry.OFFLINE in providers

    def test_anthropic_without_a_key_is_refused_with_an_actionable_message(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.setenv("LLM_PROVIDER", registry.ANTHROPIC)
        with pytest.raises(ProviderError) as caught:
            registry.build_providers(llm_provider=registry.ANTHROPIC)
        assert "ANTHROPIC_API_KEY" in str(caught.value)

    def test_offline_never_requires_credentials(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        monkeypatch.setenv("LLM_PROVIDER", registry.OFFLINE)
        assert registry.build_providers(llm_provider=registry.OFFLINE).router is not None


class _Message:
    def __init__(self, content: str) -> None:
        self.content = content


class _Choice:
    def __init__(self, content: str) -> None:
        self.message = _Message(content)


class _Usage:
    def __init__(self, prompt: int, completion: int) -> None:
        self.prompt_tokens = prompt
        self.completion_tokens = completion


class _Response:
    def __init__(self, content: str, usage: _Usage | None, model: str = "stub-model") -> None:
        self.choices = [_Choice(content)]
        self.usage = usage
        self.model = model


class _Raising:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc


class _Completions:
    """Replays a script of responses/errors and records the requests."""

    def __init__(self, script: list[object]) -> None:
        self.script = script
        self.requests: list[dict[str, Any]] = []

    async def create(self, **kwargs: Any) -> _Response:
        self.requests.append(kwargs)
        outcome = self.script.pop(0)
        if isinstance(outcome, _Raising):
            raise outcome.exc
        assert isinstance(outcome, _Response)
        return outcome


class _FakeClient:
    def __init__(self, script: list[object]) -> None:
        self.completions = _Completions(script)
        self.chat = type("Chat", (), {"completions": self.completions})()


class _ProviderHTTPError(Exception):
    """Mirrors the SDK exception shape the adapter inspects."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"http {status_code}")
        self.status_code = status_code


class TestOpenAICompat:
    """Wire format, retries and usage parsing of the OpenAI-compatible adapter."""

    def _llm(self, client: _FakeClient) -> OpenAICompatChatLLM:
        return OpenAICompatChatLLM(
            model="deepseek-chat",
            base_url="http://stub.local/v1",
            api_key="test-key",
            client=client,
        )

    def test_complete_parses_content_and_usage(self) -> None:
        client = _FakeClient([_Response("hello", _Usage(11, 7))])
        reply = asyncio.run(
            self._llm(client).complete_with_usage(
                "system", [{"role": "user", "content": "hi"}]
            )
        )
        assert reply.text == "hello"
        assert (reply.usage.input_tokens, reply.usage.output_tokens) == (11, 7)
        request = client.completions.requests[0]
        assert request["model"] == "deepseek-chat"
        assert request["messages"][0]["role"] == "system"

    def test_missing_usage_is_estimated_not_invented(self) -> None:
        client = _FakeClient([_Response("abcdefgh", None)])
        reply = asyncio.run(self._llm(client).complete_with_usage("abcd", []))
        assert reply.usage.input_tokens == 1
        assert reply.usage.output_tokens == 2

    def test_retries_a_transient_error_then_succeeds(self) -> None:
        client = _FakeClient(
            [_Raising(_ProviderHTTPError(429)), _Response("ok", _Usage(1, 1))]
        )
        assert asyncio.run(self._llm(client).complete("s", [])) == "ok"
        assert len(client.completions.requests) == 2

    def test_non_retryable_error_surfaces_immediately(self) -> None:
        client = _FakeClient([_Raising(_ProviderHTTPError(400))])
        with pytest.raises(ProviderError) as caught:
            asyncio.run(self._llm(client).complete("s", []))
        assert caught.value.retryable is False
        assert caught.value.status == 400

    def test_exhausted_retries_raise_a_retryable_error(self) -> None:
        client = _FakeClient([_Raising(_ProviderHTTPError(503)) for _ in range(3)])
        with pytest.raises(ProviderError) as caught:
            asyncio.run(self._llm(client).complete("s", []))
        assert caught.value.retryable is True
        assert len(client.completions.requests) == 3

    def test_missing_key_is_reported_not_guessed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_COMPAT_API_KEY", raising=False)
        llm = OpenAICompatChatLLM(model="m", base_url="http://stub.local/v1")
        with pytest.raises(ProviderError) as caught:
            asyncio.run(llm.complete("s", []))
        assert "OPENAI_COMPAT_API_KEY" in str(caught.value)

    def test_stream_answer_chunks_and_cites_sections(self) -> None:
        section = SimpleNamespace(
            title="Warranty", page_start=142, page_end=148, context="Excluded: misuse."
        )
        empty = SimpleNamespace(title="Empty", page_start=1, page_end=2, context="")
        client = _FakeClient([_Response("The warranty excludes misuse.", _Usage(5, 5))])
        chunks = asyncio.run(
            _collect(self._llm(client).stream_answer("what is excluded?", [section, empty]))
        )
        assert "".join(chunks) == "The warranty excludes misuse."
        turns = client.completions.requests[0]["messages"]
        joined = " ".join(turn["content"] for turn in turns)
        assert "Warranty" in joined and "Excluded" in joined
        assert "Empty" not in joined

    def test_estimate_tokens_is_never_negative(self) -> None:
        assert estimate_tokens("") == 0
        assert estimate_tokens("abcd") == 1


async def _collect(iterator: Any) -> list[str]:
    """Drain an async iterator into a list."""
    return [chunk async for chunk in iterator]
