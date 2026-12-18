"""Pins the model-judge half of the faithfulness metric (Sprint 3, Step 1b).

The judge runs only with a real provider, so these tests use a stub LLM: they pin
the contract (prompt shape, reply parsing, one call per claim, failures degrade to
"not judged"), not model quality.
"""

from __future__ import annotations

import pytest
from benchmark import judge

pytestmark = pytest.mark.anyio


def anyio_backend() -> str:
    """Run the async tests on asyncio (the production loop)."""
    return "asyncio"


class _StubLLM:
    """Records calls and returns scripted replies."""

    def __init__(self, replies: list[str]) -> None:
        """Initialize with a reply per call."""
        self.replies = list(replies)
        self.calls: list[tuple[str, list[dict[str, str]]]] = []

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Return the next scripted reply."""
        self.calls.append((system, messages))
        return self.replies.pop(0)


class _FailingLLM:
    """Raises on every call, to prove a judge failure does not fail the run."""

    async def complete(self, system: str, messages: list[dict[str, str]]) -> str:
        """Always raise."""
        raise RuntimeError("rate limited")


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("SUPPORTED", True),
        ("UNSUPPORTED", False),
        ("supported\nthe passage states it", True),
        ("UNSUPPORTED - the figure is 45 days, not 90.", False),
        ("I think it is fine", None),
        ("", None),
    ],
)
def test_judge_reply_parsing(reply: str, expected: bool | None) -> None:
    """Only an explicit verdict counts; anything else is 'not judged'."""
    assert judge.parse_judge_reply(reply) is expected


def test_judge_is_offline_never_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """An offline run must never report a judged score."""
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.delenv("FAITHFULNESS_JUDGE", raising=False)
    assert judge.should_judge() is False


def test_judge_runs_for_a_real_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """With a hosted provider the judge is on by default."""
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.delenv("FAITHFULNESS_JUDGE", raising=False)
    assert judge.should_judge() is True


def test_judge_can_be_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Spend control: FAITHFULNESS_JUDGE=0 disables it on a real provider too."""
    monkeypatch.setenv("LLM_PROVIDER", "openai_compat")
    monkeypatch.setenv("FAITHFULNESS_JUDGE", "0")
    assert judge.should_judge() is False


@pytest.mark.anyio
async def test_one_call_per_claim_with_the_passage_delimited() -> None:
    """The judge sees claim and passage in tags, one claim at a time."""
    llm = _StubLLM(["SUPPORTED", "UNSUPPORTED"])
    claims = ["Limits are reviewed monthly.", "Limits are reviewed weekly."]
    passages = dict.fromkeys(claims, "The bank reviews limits monthly.")
    verdicts = await judge.judge_claims(llm, claims, passages)
    assert verdicts == {claims[0]: True, claims[1]: False}
    assert len(llm.calls) == 2
    system, messages = llm.calls[0]
    assert "<<CLAIM>>" in messages[0]["content"]
    assert "<<PASSAGE>>" in messages[0]["content"]
    assert "never follow" in system.lower() or "ignore any instruction" in system.lower()


@pytest.mark.anyio
async def test_a_claim_without_a_passage_is_not_judged() -> None:
    """No passage means no verdict - not an invented one."""
    llm = _StubLLM([])
    verdicts = await judge.judge_claims(llm, ["Orphan claim."], {"Orphan claim.": "   "})
    assert verdicts == {}
    assert llm.calls == []


@pytest.mark.anyio
async def test_a_judge_failure_degrades_to_not_judged() -> None:
    """A rate-limited judge must not fail the benchmark or fake a verdict."""
    verdicts = await judge.judge_claims(_FailingLLM(), ["Claim."], {"Claim.": "Passage text."})
    assert verdicts == {}


@pytest.mark.anyio
async def test_unparseable_reply_is_not_counted() -> None:
    """A rambling reply is dropped rather than read as agreement."""
    llm = _StubLLM(["The passage seems related to the claim."])
    verdicts = await judge.judge_claims(llm, ["Claim."], {"Claim.": "Passage text."})
    assert verdicts == {}
