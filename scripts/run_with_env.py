"""Load a local env file into the environment, then run a command.

Why this exists: the benchmark reads providers from ``os.environ`` (the shipped
adapters, ``benchmark/runner.py``, ``benchmark/judge.py``), while pydantic's
``Settings`` reads ``.env`` on its own. Editing ``.env`` therefore does *not* reach the
adapters, and exporting by hand in every shell is what got us a blocked Sprint 3 in the
first place. This loader makes one file the single place a key is pasted:

    python scripts/run_with_env.py -- python scripts/provider_smoke.py
    python scripts/run_with_env.py -- python -m benchmark.runner --split dev
    python scripts/run_with_env.py --check

Safety rules (sprint rule 4 — keys from the environment only, never printed, never
committed):

* the env file is local-only; ``.gitignore`` covers ``.env`` and ``.env.*``;
* values are **never** printed — ``--check`` prints set/unset plus length only;
* a value that still looks like a placeholder (``KEY_HERE``, ``replace-with-…``,
  ``<...>``, empty) counts as unset, so a forgotten paste fails loudly here instead of
  turning into a confusing HTTP 401;
* the child process inherits the environment; the file is not re-read by the child.

Exit codes: 0 success, 2 misconfiguration (missing/placeholder required variable),
otherwise the child command's own exit code.
"""

from __future__ import annotations

import argparse
import os
import shlex

# Used only to run the command given on this repo's own command line (never from
# the env file), so the 'untrusted input' concern does not apply.
import subprocess  # nosec B404
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_FILE = ".env.sprint3"

REQUIRED: tuple[str, ...] = (
    "LLM_PROVIDER",
    "OPENAI_COMPAT_BASE_URL",
    "OPENAI_COMPAT_API_KEY",
    "ROUTER_MODEL",
    "GENERATION_MODEL",
)
"""Variables a real-model benchmark run needs (names from ``backend/app/settings.py``)."""

OPTIONAL: tuple[str, ...] = (
    "FAITHFULNESS_JUDGE",
    "FAITHFULNESS_JUDGE_MODEL",
    "EMBEDDING_PROVIDER",
    "GENERATION_MAX_TOKENS",
    "ROUTER_MAX_TOKENS",
)
"""Useful but not required."""

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "key_here",
    "replace-with",
    "replace_with",
    "your-key",
    "your_key",
    "changeme",
    "xxx",
)
"""Substrings that mean "the user has not pasted a real value yet"."""


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse a simple ``KEY=VALUE`` env file.

    Comments (``#``) and blank lines are ignored; a trailing ``\\r`` is stripped so a
    Windows-edited file still works; surrounding single or double quotes are removed.

    Args:
        path: The env file.

    Returns:
        The key/value pairs, in file order.

    Raises:
        FileNotFoundError: When the file does not exist.
    """
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip("\r").strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key or not key.replace("_", "").isalnum():
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def is_placeholder(value: str) -> bool:
    """Return True when ``value`` is empty or an un-pasted placeholder.

    Args:
        value: The raw value.

    Returns:
        True when the value cannot be a real credential.
    """
    lowered = value.strip().lower()
    if not lowered:
        return True
    if lowered.startswith("<") and lowered.endswith(">"):
        return True
    if lowered in {"key_here", "sk-...", "xai-...", "gsk_..."}:
        return True
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def apply(values: dict[str, str], environ: dict[str, str] | None = None) -> dict[str, str]:
    """Apply parsed values to an environment mapping.

    An empty or placeholder value is skipped rather than applied, so it cannot
    silently override a usable value already exported in the shell.

    Args:
        values: Parsed file values.
        environ: Target mapping (defaults to ``os.environ``).

    Returns:
        The mapping that was written to.
    """
    target = os.environ if environ is None else environ
    for key, value in values.items():
        if is_placeholder(value):
            continue
        target[key] = value
    return target


def report(values: dict[str, str], environ: dict[str, str] | None = None) -> list[str]:
    """Build a masked status table (names and lengths only, never values).

    Args:
        values: Parsed file values.
        environ: Environment to inspect (defaults to ``os.environ``).

    Returns:
        Lines such as ``OPENAI_COMPAT_API_KEY  set (len 51)``.
    """
    target = os.environ if environ is None else environ
    lines: list[str] = []
    for name in REQUIRED + OPTIONAL:
        raw = values.get(name, "")
        effective = target.get(name, "") or raw
        if is_placeholder(effective):
            lines.append(f"  {name:28s} UNSET (paste it in the env file)")
        else:
            lines.append(f"  {name:28s} set (len {len(effective)})")
    return lines


def main(argv: list[str] | None = None) -> int:
    """Load the env file and run the command.

    Args:
        argv: Argument vector (``None`` uses ``sys.argv``).

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(
        description="Load a local env file, then run a command.",
        usage="%(prog)s [--env-file FILE] [--check] -- command [args...]",
    )
    parser.add_argument("--env-file", default=DEFAULT_ENV_FILE, help="env file to load")
    parser.add_argument("--check", action="store_true", help="print masked status and exit")
    known, command = parser.parse_known_args(argv)
    if command and command[0] == "--":
        command = command[1:]

    path = Path(known.env_file)
    if not path.is_absolute():
        path = ROOT / path
    if not path.is_file():
        print(f"MISCONFIGURED: {path} not found.", file=sys.stderr)
        print(
            "  Create it (it is gitignored) with LLM_PROVIDER, "
            "OPENAI_COMPAT_BASE_URL, OPENAI_COMPAT_API_KEY, ROUTER_MODEL, GENERATION_MODEL.",
            file=sys.stderr,
        )
        return 2

    values = parse_env_file(path)
    apply(values)
    print(f"env: {path.name} loaded into this process", file=sys.stderr)
    for line in report(values):
        print(line, file=sys.stderr)

    missing = [
        name
        for name in REQUIRED
        if is_placeholder(os.environ.get(name, "") or values.get(name, ""))
    ]
    if missing:
        print("MISCONFIGURED: still unset/placeholder: " + ", ".join(missing), file=sys.stderr)
        print(
            "  Paste the real value in the env file (a key is never printed back).",
            file=sys.stderr,
        )
        return 2
    if known.check:
        print("env: configuration complete", file=sys.stderr)
        return 0

    if not command:
        print("nothing to run: pass `-- <command>`", file=sys.stderr)
        return 2
    # `python scripts/foo.py` puts scripts/ (not the repo root) on sys.path, so a bare
    # `import router` fails even though the package is installed. Prepending the repo
    # root makes `python scripts/...` and `python -m ...` behave identically.
    existing = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = str(ROOT) + (os.pathsep + existing if existing else "")
    print("run: " + " ".join(shlex.quote(part) for part in command), file=sys.stderr)
    # The command comes from this repo's own documented invocations (or the user's
    # shell), never from the env file, so there is no untrusted input here.
    return subprocess.call(command, env=os.environ)  # noqa: S603  # nosec B603


if __name__ == "__main__":
    raise SystemExit(main())
