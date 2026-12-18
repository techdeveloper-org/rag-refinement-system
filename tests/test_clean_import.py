"""Clean-install guard: the API entrypoint must import with runtime deps only.

The ``backend.app.api.accounts`` module annotates request bodies with
``pydantic.EmailStr``. Pydantic only accepts that annotation when
``email-validator`` is importable, and it is pulled in by the ``pydantic[email]``
extra rather than by pydantic itself - so a wheel installed *without* that extra
raises ``ImportError`` the moment ``backend.app.main`` is imported. The Docker
image and any ``pip install .`` from a clean venv hit exactly that path, which is
why the dependency is declared as an extra in ``pyproject.toml`` and this test
pins the contract.

The same import fails if a first-party package that ``backend`` imports at module
level (``retrieval``) is missing from ``[tool.setuptools] packages``, so this
test also covers the packaging half of the release contract.
"""

from __future__ import annotations

import importlib
import subprocess
import sys
import sysconfig
from pathlib import Path

#: Third-party distributions the service imports at module import time. Each one
#: must be reachable from a runtime-only install (no ``[dev]`` extras).
_RUNTIME_DISTRIBUTIONS = ("email-validator", "pydantic", "fastapi", "uvicorn")

#: First-party packages that ``backend`` imports at module level. They must be
#: listed in ``[tool.setuptools] packages`` or an installed wheel omits them.
_FIRST_PARTY_PACKAGES = ("backend", "ingestion", "router", "db", "retrieval")


def test_email_validator_is_importable() -> None:
    """``pydantic[email]`` must pull in ``email_validator``."""
    module = importlib.import_module("email_validator")
    assert module.__version__


def test_email_str_annotation_is_accepted() -> None:
    """A model annotated with ``EmailStr`` must build (not raise at import)."""
    from pydantic import BaseModel, EmailStr

    class _Signup(BaseModel):
        email: EmailStr

    assert str(_Signup(email="user@example.com").email) == "user@example.com"


def test_api_entrypoint_imports() -> None:
    """Importing the ASGI app must not raise ``ImportError``."""
    module = importlib.import_module("backend.app.main")
    assert getattr(module, "app", None) is not None


def test_accounts_router_is_mounted() -> None:
    """The module that needs ``EmailStr`` is imported by the app itself."""
    main = importlib.import_module("backend.app.main")
    assert "backend.app.api.accounts" in sys.modules
    # Read the OpenAPI path table rather than app.routes: fastapi>=0.168 nests
    # included routers (fastapi.routing._IncludedRouter) whose route objects
    # expose no .path, so walking app.routes silently sees only the docs pages.
    paths = set(main.app.openapi()["paths"])
    assert "/v1/auth/signup" in paths, sorted(paths)


def test_first_party_packages_are_importable() -> None:
    """Every first-party package ``backend`` imports at module level resolves."""
    for package in _FIRST_PARTY_PACKAGES:
        assert importlib.import_module(package) is not None


def test_pyproject_declares_email_extra() -> None:
    """``pydantic[email]`` is declared, not left to a developer's environment.

    Guards against a future edit that drops the extra and silently re-breaks a
    clean install (the failure only shows up outside the dev venv).
    """
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    assert "pydantic[email]" in text, "pydantic[email] missing from dependencies"


def test_wheel_packages_cover_first_party_imports() -> None:
    """``[tool.setuptools] packages`` lists every first-party package."""
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    for package in _FIRST_PARTY_PACKAGES:
        assert f'"{package}"' in text, f"{package} missing from setuptools packages"


def test_runtime_dependencies_installed_without_dev_extras() -> None:
    """Each runtime dependency resolves in the interpreter running the suite.

    This is a cheap proxy for the CI job that builds a throwaway venv with
    ``pip install .`` (no extras); that job is the real gate and runs on every
    push, this test keeps a local failure visible.
    """
    from importlib.metadata import PackageNotFoundError, version

    site = sysconfig.get_paths().get("purelib", "")
    for distribution in _RUNTIME_DISTRIBUTIONS:
        try:
            assert version(distribution)
        except PackageNotFoundError:  # pragma: no cover - clean-install failure
            raise AssertionError(
                f"{distribution} is not installed (site-packages: {site}); "
                "a runtime dependency is undeclared in pyproject.toml"
            ) from None


def test_import_in_subprocess_succeeds() -> None:
    """A fresh interpreter with no test plugins can import the app (smoke)."""
    completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [sys.executable, "-c", "import backend.app.main; print('OK')"],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert "OK" in completed.stdout
