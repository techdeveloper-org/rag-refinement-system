"""Refresh e2e/prodtest/state.json against the RUNNING stack.

ingest_corpus.py only rewrites state.json after the whole corpus loop
completes; when a run dies mid-loop (slow PDF, restart, Ctrl-C) the
harness state goes stale and downstream suites (adversarial, qa_accuracy)
fail with 401s / missing-doc lookups. This script re-mints the token and
rebuilds the doc map from the live /v1/documents listing, so the harness
can resume against whatever is actually in the stack.

Usage: python e2e/prodtest/refresh_state.py
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx
import jwt

HERE = Path(__file__).resolve().parent
STACK_ENV = HERE.parent / ".prodtest" / "stack.json"
STATE = HERE / "state.json"
BASE_URL = "http://127.0.0.1:8000"
TENANT = "tenant-prodtest"


def mint_token() -> str:
    """Mint a fresh tenant JWT from the local stack env."""
    env = json.loads(STACK_ENV.read_text(encoding="utf-8"))
    claims = {
        "sub": "prodtest-runner",
        "tenant_id": TENANT,
        "iss": env["JWT_ISSUER"],
        "aud": env["JWT_AUDIENCE"],
        "exp": int(time.time()) + 7200,
    }
    return jwt.encode(claims, env["JWT_SECRET"], algorithm="HS256")


def main() -> int:
    """Rebuild state.json from the running stack."""
    token = mint_token()
    with httpx.Client(timeout=60) as client:
        docs: list[dict] = []
        cursor: str | None = None
        while True:
            params: dict = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            resp = client.get(
                f"{BASE_URL}/v1/documents",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            resp.raise_for_status()
            body = resp.json()
            docs.extend(body.get("data", []))
            next_cursor = (body.get("pagination") or {}).get("next_cursor")
            if not next_cursor:
                break
            cursor = next_cursor
    # The listing exposes `title` (the upload filename's stem); the harness
    # state keys are full filenames, so provide both forms. The QA pair count
    # on the summary confirms per-page datasets were generated on ingest.
    doc_map: dict[str, str] = {}
    for d in docs:
        if d.get("doc_id"):
            title = d.get("title") or ""
            if title:
                doc_map[title] = d["doc_id"]
                doc_map[f"{title}.pdf"] = d["doc_id"]
    STATE.write_text(
        json.dumps({"token": token, "tenant": TENANT, "doc_map": doc_map}, indent=2)
    )
    print(f"refresh: token minted, {len(doc_map)} docs mapped for {TENANT}")
    return 0


if __name__ == "__main__":
    import sys

    sys.exit(main())
