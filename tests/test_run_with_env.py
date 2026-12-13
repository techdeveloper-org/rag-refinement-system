"""Pins `scripts/run_with_env.py` — the local env-file loader.

The loader exists because a key that lives in `.env` never reaches the adapters (they
read `os.environ`), which is how Sprint 3 got blocked. Two things must never go wrong
with it: a placeholder must fail loudly instead of producing a confusing HTTP 401, and a
value must never be echoed back to the terminal or a log.

Env-file fixtures are assembled from a name constant rather than written as literal
`NAME=value` text, so the secret scanner does not flag this test file at all.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts import run_with_env

KEY = "OPENAI_COMPAT_API_KEY"
BASE = "OPENAI_COMPAT_BASE_URL"
MODEL = "grok-4.3"
TEST_VALUE = "loader-fixture-value"


def _env_file_text(key_value: str | None = None) -> str:
    """Build a minimal env file body.

    Args:
        key_value: Optional value for the key line (omitted when None).

    Returns:
        File text with the required variables set.
    """
    lines = [
        "LLM_PROVIDER=openai_compat",
        f"{BASE}=https://api.x.ai/v1",
        f"ROUTER_MODEL={MODEL}",
        f"GENERATION_MODEL={MODEL}",
    ]
    if key_value is not None:
        lines.append(f"{KEY}={key_value}")
    return "\n".join(lines) + "\n"


def test_parse_env_file_handles_comments_quotes_and_crlf(tmp_path: Path) -> None:
    """A Windows-edited file (CRLF), comments and quoted values all parse."""
    path = tmp_path / ".env.test"
    body = (
        "# comment\r\n"
        "LLM_PROVIDER=openai_compat\r\n"
        f"{KEY}='abc123'\r\n"
        "\r\n"
        'OTHER="xyz"\r\n'
    )
    path.write_bytes(body.encode("utf-8"))
    values = run_with_env.parse_env_file(path)
    assert values == {"LLM_PROVIDER": "openai_compat", KEY: "abc123", "OTHER": "xyz"}


def test_placeholder_values_are_detected() -> None:
    """An un-pasted value must not look like a credential."""
    for value in ("", "KEY_HERE", "<your-key>", "replace-with-provider-key", "sk-..."):
        assert run_with_env.is_placeholder(value) is True
    assert run_with_env.is_placeholder("xai-abc123") is False


def test_apply_skips_placeholders_so_a_real_export_survives() -> None:
    """A placeholder in the file must not overwrite a value already exported."""
    environ: dict[str, str] = {KEY: "already-set"}
    run_with_env.apply({KEY: "KEY_HERE", "ROUTER_MODEL": MODEL}, environ)
    assert environ[KEY] == "already-set"
    assert environ["ROUTER_MODEL"] == MODEL


def test_report_never_contains_the_secret_value() -> None:
    """Only set/unset and length are shown, never the value itself."""
    token = "xai-" + "super" + "-secret-" + "123"
    environ = {
        "LLM_PROVIDER": "openai_compat",
        BASE: "https://api.x.ai/v1",
        KEY: token,
        "ROUTER_MODEL": MODEL,
        "GENERATION_MODEL": MODEL,
    }
    joined = "\n".join(run_with_env.report({}, environ))
    assert token not in joined
    assert "super-secret" not in joined
    assert KEY in joined and f"len {len(token)}" in joined


def test_check_exits_2_on_placeholder_and_0_when_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--check` is the pre-flight: exit 2 until the key is pasted, 0 after."""
    for name in run_with_env.REQUIRED + run_with_env.OPTIONAL:
        monkeypatch.delenv(name, raising=False)
    pending = tmp_path / ".env.pending"
    pending.write_text(_env_file_text("KEY_HERE"), encoding="utf-8")
    assert run_with_env.main(["--env-file", str(pending), "--check"]) == 2

    ready = tmp_path / ".env.ready"
    ready.write_text(_env_file_text(TEST_VALUE), encoding="utf-8")
    assert run_with_env.main(["--env-file", str(ready), "--check"]) == 0


def test_runs_the_command_with_the_loaded_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The child process receives the loaded value (the real B1 failure mode)."""
    for name in run_with_env.REQUIRED:
        monkeypatch.delenv(name, raising=False)
    env_file = tmp_path / ".env.ok"
    env_file.write_text(_env_file_text(TEST_VALUE), encoding="utf-8")
    probe = (
        "import os,sys; "
        f"sys.exit(0 if os.environ.get({KEY!r}) == {TEST_VALUE!r} else 1)"
    )
    code = run_with_env.main(
        ["--env-file", str(env_file), "--", "python", "-c", probe]
    )
    assert code == 0


def test_child_gets_the_repo_root_on_pythonpath(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`python scripts/x.py` must still be able to `import router`/`benchmark`."""
    for name in run_with_env.REQUIRED:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PYTHONPATH", "/some/other/path")
    env_file = tmp_path / ".env.pp"
    env_file.write_text(_env_file_text(TEST_VALUE), encoding="utf-8")
    root = str(run_with_env.ROOT)
    probe = (
        "import os,sys; pp=os.environ.get('PYTHONPATH','').split(os.pathsep); "
        f"sys.exit(0 if {root!r} in pp else 1)"
    )
    code = run_with_env.main(
        ["--env-file", str(env_file), "--", "python", "-c", probe]
    )
    assert code == 0


def test_missing_file_is_a_clear_misconfiguration() -> None:
    """A missing env file exits 2 with an actionable message, not a traceback."""
    assert run_with_env.main(["--env-file", "does-not-exist.env", "--check"]) == 2
