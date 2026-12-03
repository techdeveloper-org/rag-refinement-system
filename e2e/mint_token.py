"""Mint a short-lived dev JWT for end-to-end verification (local dev only).

Reads JWT_SECRET / JWT_ISSUER / JWT_AUDIENCE from the project .env so the token
matches the running API's validation settings. Never used outside local dev.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import jwt
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def mint(tenant_id: str = "tenant-e2e", subject: str = "e2e-runner", ttl: int = 3600) -> str:
    env = dotenv_values(ROOT / ".env")
    import json
    import os

    local_stack = Path(__file__).resolve().parent / ".local" / "stack.json"
    if local_stack.exists():
        env.update(json.loads(local_stack.read_text(encoding="utf-8")))

    def _get(key: str) -> str | None:
        """Resolve a setting from the process environment, then .env."""
        return os.environ.get(key) or env.get(key)

    secret = _get("JWT_SECRET")
    if not secret:
        raise SystemExit("JWT_SECRET missing from .env")
    claims = {
        "sub": subject,
        "tenant_id": tenant_id,
        "iss": _get("JWT_ISSUER"),
        "exp": int(time.time()) + ttl,
    }
    if _get("JWT_AUDIENCE"):
        claims["aud"] = _get("JWT_AUDIENCE")
    return jwt.encode(claims, secret, algorithm="HS256")


if __name__ == "__main__":
    tenant = sys.argv[1] if len(sys.argv) > 1 else "tenant-e2e"
    print(mint(tenant))
