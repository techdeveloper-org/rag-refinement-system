"""The benchmark must answer with the REAL generator when a real provider is set.

``benchmark/stages.py`` used to instantiate ``ExtractiveGenerationLLM``
unconditionally, so a "real provider" run measured a real router against an
offline reader (BLOCKERS.md B3). Every ``answer_correctness`` / ``refusal_rate``
number produced by the harness was therefore a floor, never a real-model number.

This module pins the fix:

* an offline provider still gets the shipped extractive answerer, with the
  production answerability threshold;
* any non-offline provider gets the generator the shipped factory
  (``backend.app.providers.registry.build_generation``) builds, so the benchmark
  measures the same product path as ``POST /v1/answer``;
* a hosted generator's refusal ("the context does not contain the answer") is
  detected, because the extractive marker list does not apply to it;
* the report's provider triple names the generator that actually ran.
"""

from __future__ import annotations

from typing import Any

import benchmark.stages as stages
import pytest

from backend.app.api.interfaces import RoutedSection

pytestmark = pytest.mark.anyio


def anyio_backend() -> str:
    """Run the async tests on asyncio (the production loop)."""
    return "asyncio"



class _RecordingGenerator:
    """A stand-in hosted generator that records the sections it was given."""

    def __init__(self, answer: str) -> None:
        """Initialize with the text this generator will emit."""
        self.answer = answer
        self.calls: list[tuple[str, int]] = []

    async def stream_answer(self, query: str, sections: list[RoutedSection]) -> Any:
        """Yield the configured answer, recording the call."""
        self.calls.append((query, len(sections)))
        yield self.answer


def _stage_with_one_section() -> stages.DocumentStage:
    """Build a minimal document stage: two pages, two TOC sections."""
    return stages.DocumentStage(
        doc_id="doc-1",
        page_count=2,
        scenario="B",
        toc=[
            {
                "section_id": "001",
                "title": "2.3 Interest Rate Risk",
                "level": 2,
                "page_start": 1,
                "page_end": 2,
                "summary": "Interest rate risk limits and reporting cadence.",
            },
            {
                "section_id": "002",
                "title": "3. Annual Return Filing",
                "level": 2,
                "page_start": 2,
                "page_end": 2,
                "summary": "Prudential filing schedule, forms and deadlines.",
            },
        ],
        pages=[
            "The bank shall set interest rate risk limits as a share of net interest income.",
            "The risk committee reports breaches to the board quarterly.",
        ],
    )


@pytest.mark.anyio
async def test_offline_provider_uses_the_shipped_extractive_answerer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``LLM_PROVIDER=offline`` keeps the deterministic answerer (no key, no network)."""
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    generator, name = stages.build_answer_generator()
    assert generator.__class__.__name__ == "ExtractiveGenerationLLM"
    assert "offline" in name.lower()


@pytest.mark.anyio
async def test_hosted_provider_does_not_use_the_extractive_answerer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-offline provider must build the shipped generator, not the extractive one."""
    fake = _RecordingGenerator("Interest rate limits are reviewed monthly.")
    built_for: list[str] = []

    def _fake_build_generation(provider: str) -> Any:
        built_for.append(provider)
        return fake

    monkeypatch.setattr(
        "backend.app.providers.registry.build_generation", _fake_build_generation
    )

    def _explode(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "the offline extractive answerer must not be built for a hosted provider"
        )

    monkeypatch.setattr(
        "backend.app.adapters.generation.ExtractiveGenerationLLM", _explode
    )

    generator, name = stages.build_answer_generator("openai_compat")
    assert generator is fake
    assert built_for == ["openai_compat"]
    assert "openai_compat" in name


@pytest.mark.anyio
async def test_generate_answer_routes_the_hosted_generator_through_the_shipped_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``generate_answer`` must call the hosted generator with the routed sections."""
    fake = _RecordingGenerator("Interest rate limits are reviewed monthly.")
    monkeypatch.setattr(
        "backend.app.providers.registry.build_generation", lambda provider: fake
    )
    stage = _stage_with_one_section()
    text, refused = await stages.generate_answer(
        stage,
        "How often are interest rate risk limits reviewed?",
        [{"section_id": "001", "confidence": 0.9}],
        provider="openai_compat",
    )
    assert text == "Interest rate limits are reviewed monthly."
    assert refused is False
    assert fake.calls == [("How often are interest rate risk limits reviewed?", 1)]


@pytest.mark.parametrize(
    "answer",
    [
        "The provided context does not contain the answer to this question.",
        "I cannot answer this from the routed sections.",
        "The context does not say how often limits are reviewed.",
        "There is no information in the provided sections about this.",
    ],
)
def test_hosted_abstentions_are_recognised_as_refusals(answer: str) -> None:
    """A hosted model declining is a refusal, even though it uses different words."""
    assert stages.answer_is_refusal(answer, provider="openai_compat") is True


@pytest.mark.parametrize(
    "answer",
    [
        "The bank reviews interest rate risk limits monthly.",
        "Limits are set as a share of net interest income and reported quarterly.",
    ],
)
def test_hosted_grounded_answers_are_not_refusals(answer: str) -> None:
    """A grounded sentence is an answer, not a refusal."""
    assert stages.answer_is_refusal(answer, provider="openai_compat") is False


def test_offline_refusal_markers_still_apply_to_the_extractive_answerer() -> None:
    """The extractive marker list keeps working for the offline answerer."""
    marker = stages.REFUSAL_MARKERS[0]
    assert stages.answer_is_refusal(f"... {marker} ...", provider="offline") is True
