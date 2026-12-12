"""Production-posture guard (APP_ENV=production fail-fast) unit tests."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.app.settings import Settings

# Direct construction reads the developer's .env; tests pin the env file off.
_ENV_FILE_NONE = {"_env_file": None}

_STRONG_JWT = "p" * 40
_STRONG_SALT = "s" * 20
_STRONG_CORS = '["https://app.example.com"]'


def _settings_env(monkeypatch: pytest.MonkeyPatch, **overrides: str) -> dict[str, str]:
    monkeypatch.setenv("RAG_SETTINGS_ENV_FILE", "")
    env = {
        "APP_ENV": "production",
        "JWT_SECRET": _STRONG_JWT,
        "API_KEY_SALT": _STRONG_SALT,
        "CORS_ALLOWED_ORIGINS": _STRONG_CORS,
    }
    env.update(overrides)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return env


class TestProductionPosture:
    """APP_ENV=production refuses insecure configuration; dev is unaffected."""

    def test_strong_config_accepted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch)
        settings = Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]
        assert settings.app_env == "production"

    def test_placeholder_jwt_secret_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch, JWT_SECRET="replace-with-jwt-signing-secret")  # noqa: S106 - known placeholder
        with pytest.raises(ValidationError, match="placeholder"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_short_jwt_secret_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch, JWT_SECRET="too-short")  # noqa: S106 - test fixture
        with pytest.raises(ValidationError, match="at least 32 characters"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_placeholder_salt_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch, API_KEY_SALT="__inject_from_secret_manager__")
        with pytest.raises(ValidationError, match="placeholder"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_wildcard_cors_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch, CORS_ALLOWED_ORIGINS='["*"]')
        with pytest.warns(UserWarning, match="CORS is configured to allow all origins"):
            with pytest.raises(ValidationError, match="CORS"):
                Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_empty_cors_origins_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """An empty allow-list is as undefined as '*' - refuse to start.

        An empty list silently denies every browser origin, which turns a
        missing CORS_ALLOWED_ORIGINS in a production manifest into a
        same-origin-only deployment nobody notices until the web client breaks.
        The deployment must state its origins explicitly.
        """
        _settings_env(monkeypatch, CORS_ALLOWED_ORIGINS="[]")
        with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_blank_cors_origins_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A blank value (unset-but-present) is treated as empty."""
        _settings_env(monkeypatch, CORS_ALLOWED_ORIGINS='["", " "]')
        with pytest.raises(ValidationError, match="CORS_ALLOWED_ORIGINS"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_development_empty_cors_origins_allowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Dev keeps working with an empty list; only production is strict."""
        monkeypatch.setenv("RAG_SETTINGS_ENV_FILE", "")
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "[]")
        settings = Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]
        assert settings.cors_allowed_origins == []

    def test_missing_jwt_secret_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _settings_env(monkeypatch)
        monkeypatch.delenv("JWT_SECRET")
        with pytest.raises(ValidationError, match="JWT_SECRET must be set"):
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]

    def test_multiple_problems_reported_together(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _settings_env(monkeypatch, JWT_SECRET="replace-with-jwt-signing-secret")  # noqa: S106 - known placeholder
        monkeypatch.delenv("API_KEY_SALT")
        with pytest.raises(ValidationError) as excinfo:
            Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]
        message = str(excinfo.value)
        assert "placeholder" in message and "API_KEY_SALT must be set" in message

    def test_development_mode_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Dev/offline runs keep working with placeholder-style secrets."""
        monkeypatch.setenv("RAG_SETTINGS_ENV_FILE", "")
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.setenv("JWT_SECRET", "test-secret-for-ci")  # noqa: S106 - test fixture
        monkeypatch.setenv("API_KEY_SALT", "test-salt-for-ci")  # noqa: S106 - test fixture
        monkeypatch.setenv("CORS_ALLOWED_ORIGINS", '["*"]')
        # Dev mode deliberately allows the wildcard; the validator warns about
        # it - assert the warning instead of letting it leak into the report.
        with pytest.warns(UserWarning, match="CORS is configured to allow all origins"):
            settings = Settings(**_ENV_FILE_NONE)  # type: ignore[call-arg]
        assert settings.app_env in {"dev", "development"}
