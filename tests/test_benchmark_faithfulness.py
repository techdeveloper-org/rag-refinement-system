"""Pins the faithfulness / citation-precision metric (Sprint 3, Step 1b).

"Faithfulness NOT MEASURED" was a Sprint-2 gate gap. These tests fix the metric's
meaning before any real-model number exists, so the reported gate cannot be
redefined to fit a result:

* a claim that quotes the cited section is supported;
* a claim that states a number the section does not contain is NOT supported,
  even when the surrounding words overlap (the numeric-document failure mode);
* a claim with no citation is attributed to the whole routed context and counted
  as uncited;
* a wrong citation means the citation is not precise;
* scaffolding sentences and refusals are not claims;
* a model judge verdict overrides the string check (and only when a real provider
  produced it).
"""

from __future__ import annotations

import pytest
from benchmark.faithfulness import (
    claim_supported_by_text,
    content_tokens,
    measure_faithfulness,
    parse_citations,
    split_claims,
)

SECTIONS = [
    {
        "section_id": "001",
        "title": "2.3 Interest Rate Risk",
        "context": (
            "The bank shall set interest rate risk limits as a share of net interest "
            "income and review them monthly. The risk committee reports breaches to "
            "the board quarterly."
        ),
    },
    {
        "section_id": "002",
        "title": "3. Annual Return Filing",
        "context": (
            "The annual return must be filed within 90 days of the financial year "
            "end, using form AR-1."
        ),
    },
]


def test_content_tokens_drop_function_words() -> None:
    """Overlap is computed on content terms, not on 'the/of/and'."""
    assert content_tokens("The limits of the risk") == ["limits", "risk"]


def test_quoted_claim_is_supported() -> None:
    """A verbatim quote from the cited section is supported."""
    claim = (
        '"The bank shall set interest rate risk limits as a share of net interest '
        'income and review them monthly." [2.3 Interest Rate Risk, pp. 2-3]'
    )
    assert claim_supported_by_text(claim, SECTIONS[0]["context"]) is True


def test_wrong_number_is_not_supported() -> None:
    """A right-sounding claim with a fabricated figure must fail."""
    claim = '"The risk committee reports breaches to the board every 45 days."'
    assert claim_supported_by_text(claim, SECTIONS[0]["context"]) is False


def test_right_number_is_supported() -> None:
    """The real figure passes, so the number check is not simply rejecting digits."""
    claim = '"The annual return must be filed within 90 days."'
    assert claim_supported_by_text(claim, SECTIONS[1]["context"]) is True


def test_citation_title_resolves_to_the_routed_section_id() -> None:
    """``[title, pp. x-y]`` is the shipped citation format and must resolve."""
    claim = "Limits are reviewed monthly [2.3 Interest Rate Risk, pp. 2-3]."
    assert parse_citations(claim, SECTIONS) == ["001"]


def test_full_width_citation_brackets_resolve() -> None:
    """A hosted model cited with U+3010/U+3011 brackets; that is still a citation.

    Observed in the Sprint-3 Groq run: gpt-oss-120b wrapped citations in full-width
    square brackets (【2.3 Interest Rate Risk pp. 2-3】). Without this the hosted
    answers would all look uncited and citation precision would be "not measured".
    """
    claim = "Limits are reviewed monthly 【2.3 Interest Rate Risk pp. 2-3】."
    assert parse_citations(claim, SECTIONS) == ["001"]


def test_bare_section_id_citation_resolves() -> None:
    """A hosted model may cite the allow-list id directly."""
    assert parse_citations("Filed within 90 days [002].", SECTIONS) == ["002"]


def test_uncited_claim_is_counted_and_attributed_to_all_context() -> None:
    """A claim without a citation still gets a verdict, and is flagged uncited."""
    result = measure_faithfulness(
        '"The annual return must be filed within 90 days of the financial year end."',
        SECTIONS,
    )
    assert result.claims_total == 1
    assert result.claims_uncited == 1
    assert result.claims_supported == 1
    assert result.citations_total == 0


def test_wrong_citation_lowers_citation_precision() -> None:
    """Citing the wrong section is a citation error even if the words exist elsewhere."""
    answer = (
        '"The annual return must be filed within 90 days of the financial year end." '
        "[2.3 Interest Rate Risk, pp. 2-3]"
    )
    result = measure_faithfulness(answer, SECTIONS)
    assert result.citations_total == 1
    assert result.citations_precise == 0
    assert result.claims_supported == 0


def test_correct_citation_gives_full_citation_precision() -> None:
    """The honest answer is supported and its citation is precise."""
    answer = (
        '"The annual return must be filed within 90 days of the financial year '
        'end." [3. Annual Return Filing, pp. 4-6]'
    )
    result = measure_faithfulness(answer, SECTIONS)
    assert result.claims_supported == result.claims_total == 1
    assert result.citations_precise == result.citations_total == 1


def test_scaffolding_sentences_are_not_claims() -> None:
    """The offline answerer's preamble/footer are not factual claims."""
    answer = (
        "Based on the routed sections, the document states: "
        '"The bank shall set interest rate risk limits as a share of net interest '
        'income and review them monthly." [2.3 Interest Rate Risk, pp. 2-3] '
        "All statements above are extracted verbatim from the retrieved sections; "
        "no content outside the routed scope was used."
    )
    claims = split_claims(answer)
    assert len(claims) == 1
    assert claims[0].startswith('"The bank shall set')


def test_two_cited_quotes_are_two_claims_not_one() -> None:
    """Each cited quote is its own claim, even when the quote ends without a full stop.

    Regression: the extractive answerer quotes sentences that end in a formula
    ("...1/sqrt(d_k)"), so a naive sentence splitter merged two quotes into one
    claim with two citations, and citation precision then demanded that both
    sections support it.
    """
    answer = (
        '"Dot-product attention is identical to our algorithm, except for the '
        'scaling factor of 1/sqrt(d_k)." [Scaled Dot-Product Attention, pp. 4-4] '
        '"Multi-head attention allows the model to jointly attend." '
        "[Multi-Head Attention, pp. 4-5]"
    )
    claims = split_claims(answer)
    assert len(claims) == 2
    assert claims[0].endswith("pp. 4-4]")
    assert claims[1].endswith("pp. 4-5]")


def test_a_refusal_asserts_no_claim() -> None:
    """A refusal is outside the faithfulness denominator, not a failure."""
    result = measure_faithfulness(
        "No section met the routing confidence threshold and no passage text was "
        "retrieved. Retrieval therefore did not run inside a section scope.",
        [],
    )
    assert result.refused is True
    assert result.claims_total == 0


def test_judge_verdict_overrides_the_string_check() -> None:
    """A model judge's verdict wins, and is marked as judged."""
    claim = '"The bank reviews interest rate risk limits yearly."'
    result = measure_faithfulness(
        claim,
        SECTIONS,
        judge_verdicts={claim: False},
    )
    assert result.claims[0].judged is True
    assert result.claims[0].supported is False
    assert result.claims[0].reason.startswith("judge")


def test_empty_context_is_not_silently_faithful() -> None:
    """With no passage text, an asserted claim is unsupported, not skipped."""
    result = measure_faithfulness(
        "The bank reviews interest rate risk limits monthly.",
        [{"section_id": "001", "title": "2.3 Interest Rate Risk", "context": ""}],
    )
    assert result.claims_total == 1
    assert result.claims_supported == 0
    assert result.claims[0].reason == "no_context"


@pytest.mark.parametrize("threshold", [0.5, 0.8, 1.0])
def test_thresholds_are_monotonic(threshold: float) -> None:
    """A higher overlap threshold cannot turn an unsupported claim into a supported one."""
    claim = '"Limits are reviewed weekly by the treasury desk."'
    low = claim_supported_by_text(claim, SECTIONS[0]["context"], threshold=0.5)
    high = claim_supported_by_text(claim, SECTIONS[0]["context"], threshold=threshold)
    assert high is False or low is True
