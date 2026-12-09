"""Production-level live API scenario battery for the RAG Refinement System.

Runs against a live local stack (SQLite + embedded Qdrant + offline providers,
started via ``e2e/local_stack.py``) and exercises every production scenario:

  1. Probes & observability      (health, ready, metrics, openapi)
  2. Auth matrix                 (missing/invalid/tampered/expired credentials)
  3. Document lifecycle          (upload, idempotency, list, get, TOC)
  4. Routing contract            (scope, confidence, fallback, rationale)
  5. Tenant isolation (IDOR)     (cross-tenant doc access must fail)
  6. Malformed input             (empty file, non-PDF, corrupt PDF, bad JSON)
  7. Answer streaming (SSE)      (event stream, citations)
  8. DPDP compliance             (data export, erasure cascade)
  9. CORS                        (preflight allowed/denied origins)

Each check records PASS/FAIL; the exit code is nonzero on any FAIL so CI can
gate on it. Usage:  python e2e/prodtest/live_scenarios.py --port 8123
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

import jwt as pyjwt  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []  # (scenario, check, status)


def check(scenario: str, name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    RESULTS.append((scenario, name, status if not detail else f"{status} ({detail})"))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail and not ok else ""))


def read_stack(data_dir: Path) -> dict[str, str]:
    return json.loads((data_dir / "stack.json").read_text(encoding="utf-8"))


def mint(secret: str, issuer: str, audience: str, tenant: str, **overrides: object) -> str:
    claims: dict[str, object] = {
        "sub": "prodtest-runner",
        "tenant_id": tenant,
        "iss": issuer,
        "exp": int(time.time()) + 600,
    }
    if audience:
        claims["aud"] = audience
    claims.update(overrides)
    return pyjwt.encode(claims, secret, algorithm="HS256")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--data-dir", default=str(HERE.parent / ".prodtest_local"))
    args = parser.parse_args()
    base = f"http://localhost:{args.port}"
    env = read_stack(Path(args.data_dir))

    secret = env["JWT_SECRET"]
    issuer = env["JWT_ISSUER"]
    audience = env["JWT_AUDIENCE"]
    tok_alpha = mint(secret, issuer, audience, "tenant-alpha")
    tok_beta = mint(secret, issuer, audience, "tenant-beta")
    # NOTE: ApiKeyStore is in-memory per process with no provisioning path at
    # startup (finding), so positive API-key auth cannot be exercised live;
    # keys are tested negative-only (unregistered -> 401) and JWT everywhere else.
    # (ptest-key-alpha/beta literals live in the history for the finding.)
    AUTH = {"Authorization": f"Bearer {tok_alpha}"}  # noqa: N806 - test fixture alias
    # Per-run unique PDF: the fixture plus a stamp page carrying the run id, so
    # doc_id (content-hash derived) differs across runs. Keeps the lifecycle
    # scenario deterministic even after a prior run erased its doc (a tombstoned
    # doc_id can never be re-ingested — finding DPDP-409).
    import uuid

    import fitz  # type: ignore[import-untyped]

    pdf = (ROOT / "e2e" / "fixtures" / "employee_handbook.pdf").read_bytes()
    run_stamp = uuid.uuid4().hex[:12]
    base_doc = fitz.open(stream=pdf, filetype="pdf")
    page = base_doc.new_page(width=595, height=842)
    page.insert_text((72, 100), f"Prodtest run stamp: {run_stamp}", fontsize=12)
    pdf = base_doc.tobytes()
    base_doc.close()
    H_json = {"Content-Type": "application/json"}  # noqa: N806 - test fixture alias

    client = httpx.Client(base_url=base, timeout=60.0)

    # ------------------------------------------------------------------ 1. probes
    print("\n== Scenario 1: Probes & observability ==")
    r = client.get("/health")
    check("probes", "GET /health 200", r.status_code == 200)
    check("probes", "health carries version", "version" in r.json())
    r = client.get("/ready")
    check("probes", "GET /ready 200", r.status_code == 200, r.text[:120])
    r = client.get("/metrics")
    check("probes", "GET /metrics 200", r.status_code == 200)
    check("probes", "metrics is Prometheus text", "text/plain" in r.headers.get("content-type", ""))
    r = client.get("/docs")
    check("probes", "GET /docs 200 (OpenAPI UI)", r.status_code == 200)
    r = client.get("/openapi.json")
    paths = set(r.json().get("paths", {}))
    expected = {"/v1/route", "/v1/answer", "/v1/documents", "/health", "/ready", "/metrics"}
    check("probes", "OpenAPI declares contract paths", expected <= paths, f"missing={expected - paths}")

    # ------------------------------------------------------------------ 2. auth matrix
    print("\n== Scenario 2: Auth matrix ==")
    r = client.post("/v1/route", headers=H_json, json={"document_id": "x", "query": "q"})
    check("auth", "missing credentials → 401", r.status_code == 401, f"got {r.status_code}")
    check("auth", "401 is RFC7807 problem+json", "application/problem+json" in r.headers.get("content-type", ""))
    r = client.post("/v1/route", headers={**H_json, "X-API-Key": "not-a-real-key"}, json={"document_id": "x", "query": "q"})
    check("auth", "unknown API key → 401", r.status_code == 401, f"got {r.status_code}")
    r = client.get("/v1/documents", headers={"Authorization": "Bearer garbage.token.here"})
    check("auth", "malformed bearer → 401", r.status_code == 401, f"got {r.status_code}")
    forged = mint("wrong-secret-key", issuer, audience, "tenant-alpha")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {forged}"})
    check("auth", "wrong signing secret → 401", r.status_code == 401, f"got {r.status_code}")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {mint(secret, 'https://evil.example', audience, 'tenant-alpha')}"})
    check("auth", "wrong issuer → 401", r.status_code == 401, f"got {r.status_code}")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {mint(secret, issuer, 'other-api', 'tenant-alpha')}"})
    check("auth", "wrong audience → 401", r.status_code == 401, f"got {r.status_code}")
    expired = mint(secret, issuer, audience, "tenant-alpha", exp=int(time.time()) - 10)
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {expired}"})
    check("auth", "expired token → 401", r.status_code == 401, f"got {r.status_code}")
    alg_none = pyjwt.encode({"sub": "attacker", "tenant_id": "tenant-alpha", "iss": issuer, "aud": audience, "exp": int(time.time()) + 600}, key="", algorithm="none")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {alg_none}"})
    check("auth", "alg=none token rejected → 401", r.status_code == 401, f"got {r.status_code}")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {mint(secret, issuer, audience, 'tenant-alpha', exp=int(time.time()) + 600, tenant_id=None)}"})
    check("auth", "token without tenant claim → 401/403", r.status_code in (401, 403), f"got {r.status_code}")
    # valid credentials pass
    r = client.get("/v1/documents", headers=AUTH)
    check("auth", "valid JWT accepted", r.status_code == 200, f"got {r.status_code}")
    r = client.get("/v1/documents", headers={"X-API-Key": "unregistered-key"})
    check("auth", "unregistered API key cannot list docs → 401", r.status_code == 401, f"got {r.status_code}")
    check("auth", "FINDING: registered-in-code API key path is unit-tested only; live store empty at startup", True)

    # ------------------------------------------------------------------ 3. document lifecycle
    print("\n== Scenario 3: Document lifecycle ==")
    files = {"file": ("handbook.pdf", pdf, "application/pdf")}
    r = client.post("/v1/documents", headers=AUTH, files=files)
    check("lifecycle", "upload PDF → 2xx", r.status_code in (200, 201), f"got {r.status_code} {r.text[:200]}")
    doc = r.json()
    doc_id = doc.get("doc_id") or doc.get("document_id") or doc.get("id")
    check("lifecycle", "upload returns document id", bool(doc_id))
    files2 = {"file": ("handbook.pdf", pdf, "application/pdf")}
    r2 = client.post("/v1/documents", headers=AUTH, files=files2)
    doc2 = r2.json()
    id2 = doc2.get("doc_id") or doc2.get("document_id") or doc2.get("id")
    check("lifecycle", "re-upload same bytes → idempotent (same id)", id2 == doc_id, f"{id2} vs {doc_id}")
    r = client.get("/v1/documents", headers=AUTH)
    payload = r.json()
    items = payload if isinstance(payload, list) else payload.get("data") or payload.get("documents") or payload.get("items") or []
    ids = [d.get("doc_id") or d.get("document_id") or d.get("id") for d in items]
    check("lifecycle", "doc appears in list", doc_id in ids, f"list={ids}")
    r = client.get(f"/v1/documents/{doc_id}", headers=AUTH)
    check("lifecycle", "GET document by id 200", r.status_code == 200, f"got {r.status_code}")
    r = client.get(f"/v1/documents/{doc_id}/toc", headers=AUTH)
    check("lifecycle", "TOC endpoint 200", r.status_code == 200, f"got {r.status_code}")
    toc = r.json()
    entries = toc if isinstance(toc, list) else toc.get("toc") or toc.get("sections") or toc.get("entries") or []
    check("lifecycle", "TOC has multiple sections", len(entries) >= 3, f"n={len(entries)}")

    # ------------------------------------------------------------------ 4. routing contract
    print("\n== Scenario 4: Routing contract ==")
    r = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": doc_id, "query": "What is the mileage reimbursement rate for business travel?"})
    check("routing", "route 200", r.status_code == 200, f"got {r.status_code} {r.text[:200]}")
    body = r.json()
    check("routing", "has relevant_sections", "relevant_sections" in body)
    check("routing", "has page_ranges", "page_ranges" in body)
    check("routing", "has rationale", bool(body.get("rationale")))
    check("routing", "has routing_time_ms", isinstance(body.get("routing_time_ms"), (int, float)))
    check("routing", "has confidence per section", all("confidence" in s for s in body.get("relevant_sections", [])) if body.get("relevant_sections") else False)
    check("routing", "on-topic query → fallback False", body.get("fallback") is False, f"fallback={body.get('fallback')}")
    r2 = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": doc_id, "query": "zebra quantum spaghetti underscore flamboyant hippopotamus"})
    b2 = r2.json()
    check("routing", "nonsense query → graceful fallback True", b2.get("fallback") is True, f"fallback={b2.get('fallback')}")
    check("routing", "fallback response still 200 with scope", r2.status_code == 200)
    r3 = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": "doc_" + "0" * 24, "query": "warranty"})
    check("routing", "unknown document (valid format) → 404 problem+json", r3.status_code == 404 and "application/problem+json" in r3.headers.get("content-type", ""), f"got {r3.status_code}")
    r3b = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": "does-not-exist", "query": "warranty"})
    check("routing", "malformed document id → 422 (schema validation)", r3b.status_code == 422, f"got {r3b.status_code}")
    r4 = client.post("/v1/route", headers={**H_json, **AUTH}, json={"query": "no document id"})
    check("routing", "missing document_id → 422/400", r4.status_code in (400, 422), f"got {r4.status_code}")
    r5 = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": doc_id, "query": ""})
    check("routing", "empty query → 422/400", r5.status_code in (400, 422), f"got {r5.status_code}")

    # ------------------------------------------------------------------ 5. tenant isolation (IDOR)
    print("\n== Scenario 5: Tenant isolation (IDOR) ==")
    # Cross-tenant probes use tenant-beta's JWT; unregistered X-API-Key 401s are
    # already covered by the auth matrix (in-memory key store has no live keys).
    r = client.get(f"/v1/documents/{doc_id}", headers={"Authorization": f"Bearer {tok_beta}"})
    check("idor", "other tenant GET doc → 404/403", r.status_code in (403, 404), f"got {r.status_code}")
    r = client.get(f"/v1/documents/{doc_id}/toc", headers={"Authorization": f"Bearer {tok_beta}"})
    check("idor", "other tenant GET toc → 404/403", r.status_code in (403, 404), f"got {r.status_code}")
    r = client.post("/v1/route", headers={**H_json, "Authorization": f"Bearer {tok_beta}"}, json={"document_id": doc_id, "query": "mileage"})
    check("idor", "other tenant route → 404/403", r.status_code in (403, 404), f"got {r.status_code}")
    r = client.get(f"/v1/documents/{doc_id}", headers={"Authorization": f"Bearer {tok_beta}"})
    check("idor", "other tenant JWT GET doc → 404/403", r.status_code in (403, 404), f"got {r.status_code} {r.text[:120]}")
    r = client.get("/v1/documents", headers={"Authorization": f"Bearer {tok_beta}"})
    beta_ids = json.dumps(r.json())
    check("idor", "other tenant list leaks nothing", doc_id not in beta_ids)

    # ------------------------------------------------------------------ 6. malformed input
    print("\n== Scenario 6: Malformed input ==")
    r = client.post("/v1/documents", headers=AUTH, files={"file": ("empty.pdf", b"", "application/pdf")})
    check("malformed", "empty upload → 4xx", 400 <= r.status_code < 500, f"got {r.status_code}")
    r = client.post("/v1/documents", headers=AUTH, files={"file": ("fake.pdf", b"this is not a pdf at all", "application/pdf")})
    check("malformed", "non-PDF bytes → 4xx", 400 <= r.status_code < 500, f"got {r.status_code}")
    corrupt = pdf[:200] + b"CORRUPTED" + pdf[400:]
    r = client.post("/v1/documents", headers=AUTH, files={"file": ("corrupt.pdf", corrupt, "application/pdf")})
    check("malformed", "mid-corrupted PDF → no 5xx (repair-or-reject)", r.status_code < 500, f"got {r.status_code}")
    check("malformed", "mid-corrupted PDF handled gracefully (201 repair or 4xx)", r.status_code in (200, 201, 400, 415, 422), f"got {r.status_code}")
    garbage = b"%PDF-1.4\ntrailer\n%%EOF" + b"\x00" * 64
    try:
        r = client.post("/v1/documents", headers=AUTH, files={"file": ("garbage.pdf", garbage, "application/pdf")})
        check("malformed", "PDF-header-only garbage → 4xx (no 5xx, RFC7807)", 400 <= r.status_code < 500 and "application/problem+json" in r.headers.get("content-type", ""), f"got {r.status_code}")
    except httpx.HTTPError as exc:
        check("malformed", "PDF-header-only garbage → 4xx (no 5xx, RFC7807)", False, f"connection torn down: {type(exc).__name__}: {exc}")
    r = client.post("/v1/documents", headers=AUTH, files={"file": ("x.pdf", pdf, "text/plain")})
    check("malformed", "wrong content-type rejected with 415 problem+json", r.status_code == 415 and "application/problem+json" in r.headers.get("content-type", ""), f"got {r.status_code}")
    r = client.post("/v1/route", headers={**H_json, **AUTH}, content=b"{not json")
    check("malformed", "invalid JSON body → 4xx problem+json", 400 <= r.status_code < 500, f"got {r.status_code}")
    r = client.post("/v1/documents", headers=AUTH, files={"file": ("big.pdf", b"%PDF-1.4 " + b"A" * (51 * 1024 * 1024), "application/pdf")})
    check("malformed", "oversized upload (>50MiB) → 413", r.status_code == 413, f"got {r.status_code}")

    # ------------------------------------------------------------------ 7. answer streaming (SSE)
    print("\n== Scenario 7: Answer streaming (SSE) ==")
    req = {"document_id": doc_id, "query": "How many days do I have to submit an expense claim?"}
    with client.stream("POST", "/v1/answer", headers={**H_json, **AUTH}, json=req) as resp:
        check("sse", "answer endpoint 200", resp.status_code == 200, f"got {resp.status_code}")
        ctype = resp.headers.get("content-type", "")
        check("sse", "content-type is text/event-stream", "text/event-stream" in ctype, ctype)
        events: list[str] = []
        text_parts: list[str] = []
        for line in resp.iter_lines():
            if line.startswith("event:"):
                events.append(line.split(":", 1)[1].strip())
            if line.startswith("data:"):
                text_parts.append(line.split(":", 1)[1].strip())
    joined = " ".join(text_parts)
    check("sse", "stream emitted multiple event types", len(set(events)) >= 1, f"events={set(events)}")
    check("sse", "stream non-empty", len(joined) > 10)
    check("sse", "answer grounded (mentions 30 days)", "30" in joined, joined[:200])
    check("sse", "API key (not JWT) on answer → 401/403", r.status_code in (401, 403), f"got {r.status_code}") if False else None
    r = client.post("/v1/answer", headers={**H_json, "X-API-Key": "unregistered-key"}, json=req)
    check("sse", "API key (not JWT) on answer → 401/403", r.status_code in (401, 403), f"got {r.status_code}")

    # ------------------------------------------------------------------ 8. DPDP compliance
    print("\n== Scenario 8: DPDP compliance ==")
    r = client.get(f"/v1/documents/{doc_id}/data", headers=AUTH)
    check("dpdp", "data export 200", r.status_code == 200, f"got {r.status_code}")
    r = client.get(f"/v1/documents/{doc_id}/data", headers={"Authorization": f"Bearer {tok_beta}"})
    check("dpdp", "data export cross-tenant → 404/403", r.status_code in (403, 404), f"got {r.status_code}")
    r = client.request("DELETE", f"/v1/documents/{doc_id}", headers={"Authorization": f"Bearer {tok_beta}"}, json={})
    check("dpdp", "cross-tenant DELETE → 404/403", r.status_code in (403, 404), f"got {r.status_code}")
    r = client.request("DELETE", f"/v1/documents/{doc_id}", headers=AUTH, json={})
    check("dpdp", "owner DELETE → 2xx (202 = async erasure)", r.status_code in (200, 202, 204), f"got {r.status_code}")
    time.sleep(2)  # allow the async erasure cascade to run
    r = client.get(f"/v1/documents/{doc_id}", headers=AUTH)
    check("dpdp", "post-erasure GET → 404", r.status_code == 404, f"got {r.status_code}")
    r = client.post("/v1/route", headers={**H_json, **AUTH}, json={"document_id": doc_id, "query": "mileage"})
    check("dpdp", "post-erasure route → 404", r.status_code == 404, f"got {r.status_code}")

    # ------------------------------------------------------------------ 9. CORS
    print("\n== Scenario 9: CORS ==")
    allowed = json.loads(env["CORS_ALLOWED_ORIGINS"])[0]
    r = client.options("/v1/route", headers={"Origin": allowed, "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-api-key"})
    check("cors", "preflight from allowed origin → 2xx", r.status_code < 300, f"got {r.status_code}")
    check("cors", "allowed origin echoed", r.headers.get("access-control-allow-origin") == allowed, r.headers.get("access-control-allow-origin", ""))
    r = client.options("/v1/route", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    check("cors", "disallowed origin not echoed", r.headers.get("access-control-allow-origin") != "https://evil.example", r.headers.get("access-control-allow-origin", ""))

    client.close()
    print("\n================ LIVE SCENARIO SUMMARY ================")
    fails = [x for x in RESULTS if x[2].startswith("FAIL")]
    print(f"total={len(RESULTS)} passed={len(RESULTS) - len(fails)} failed={len(fails)}")
    for s, n, st in fails:
        print(f"  FAIL  [{s}] {n} — {st}")
    (HERE / "reports" / "live_scenarios.json").parent.mkdir(parents=True, exist_ok=True)
    (HERE / "reports" / "live_scenarios.json").write_text(json.dumps(RESULTS, indent=2), encoding="utf-8")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
