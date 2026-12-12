"""Operator CLI (``python -m backend.admin``).

Deliberately a shell tool, not an HTTP surface: operator actions (suspend a tenant,
change a plan, read usage) are rare, must be logged, and must not be reachable with a
customer credential. Every command prints what it changed.
"""

from __future__ import annotations

__all__: list[str] = []
"""The CLI lives in :mod:`backend.admin.__main__`; importing it here would execute
the module twice under ``python -m``."""

