"""Pins the smoke test's model-id check across provider naming conventions.

Gemini's OpenAI-compatible endpoint lists ``models/gemini-2.5-flash`` but a chat
request with that exact string returns 404; it wants ``gemini-2.5-flash``. The smoke
test must still fail for a model the endpoint never listed.
"""

from __future__ import annotations

from scripts.provider_smoke import normalize_model_id


def test_models_prefix_is_ignored() -> None:
    """``models/x`` and ``x`` compare equal; case does not matter."""
    assert normalize_model_id("models/gemini-2.5-flash") == "gemini-2.5-flash"
    assert normalize_model_id("  Gemini-2.5-Flash ") == "gemini-2.5-flash"


def test_unlisted_models_still_differ() -> None:
    """Normalisation must not make every id look like every other id."""
    assert normalize_model_id("gemini-2.5-flash") != normalize_model_id("gemini-2.5-pro")
