"""Prod-test harness 2: ingest the whole downloaded corpus through the live API.

Mints a tenant JWT against the running local stack, uploads every PDF in
e2e/prodtest/corpus/ to POST /v1/documents, and records doc_id, scenario,
section count, chunk count and latency per document. Re-running is safe: the
content-hash idempotency returns the same doc_id with deduplicated=True.

Writes e2e/prodtest/reports/ingestion.json and e2e/prodtest/state.json (the
token + doc map the QA harness reuses).
Usage: python e2e/prodtest/ingest_corpus.py
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import sys
import time
from pathlib import Path

import httpx
import jwt

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
REPORTS = HERE / "reports"
STACK_ENV = HERE.parent / ".prodtest" / "stack.json"
CORPUS = HERE / "corpus"

BASE_URL = "http://127.0.0.1:8000"
TENANT = "tenant-prodtest"


def mint_token() -> str:
    """Mint a JWT using the local stack's secrets."""
    env = json.loads(STACK_ENV.read_text(encoding="utf-8"))
    import time as _time

    claims = {
        "sub": "prodtest-runner",
        "tenant_id": TENANT,
        "iss": env["JWT_ISSUER"],
        "aud": env["JWT_AUDIENCE"],
        "exp": int(_time.time()) + 7200,
    }
    return jwt.encode(claims, env["JWT_SECRET"], algorithm="HS256")


def main() -> int:
    """Ingest every PDF and persist the doc map."""
    REPORTS.mkdir(parents=True, exist_ok=True)
    token = mint_token()
    headers = {"Authorization": f"Bearer {token}"}
    rows: list[dict] = []
    doc_map: dict[str, str] = {}

    def ingest(path: Path) -> dict:
        """Upload one PDF; return a result row."""
        data = path.read_bytes()
        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=600) as client:
                resp = client.post(
                    f"{BASE_URL}/v1/documents",
                    files={"file": (path.name, data, "application/pdf")},
                    data={"title": path.stem, "domain": "prodtest"},
                    headers=headers,
                )
            ms = round((time.perf_counter() - t0) * 1000, 1)
            body = resp.json()
            return {
                "file": path.name,
                "status": resp.status_code,
                "doc_id": body.get("doc_id"),
                "pages": body.get("total_pages"),
                "ingest_status": body.get("ingest_status"),
                "sections": len(body.get("toc") or []),
                "deduplicated": body.get("deduplicated"),
                "ms": ms,
                "error": None if resp.status_code in (200, 201) else str(body)[:200],
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "file": path.name,
                "status": 0,
                "doc_id": None,
                "error": f"{type(exc).__name__}: {exc}",
            }

    pdfs = sorted(CORPUS.glob("*.pdf"))
    with cf.ThreadPoolExecutor(max_workers=1) as pool:
        for row in pool.map(ingest, pdfs):
            rows.append(row)
            mark = "PASS" if row["status"] in (200, 201) else "FAIL"
            print(
                f"  [{mark}] {row['file'][:44]:44s} status={row['status']} "
                f"pages={row.get('pages')} sections={row.get('sections')} "
                f"dedup={row.get('deduplicated')} {row.get('ms', '?')}ms",
                flush=True,
            )
            if row.get("doc_id"):
                doc_map[row["file"]] = row["doc_id"]

    ok = sum(1 for r in rows if r["status"] in (200, 201))
    (REPORTS / "ingestion.json").write_text(json.dumps(rows, indent=2))
    (HERE / "state.json").write_text(
        json.dumps({"token": token, "tenant": TENANT, "doc_map": doc_map}, indent=2)
    )
    print(f"\ningestion: {ok}/{len(rows)} succeeded")
    return 0 if ok == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
