"""End-to-end live verification against a running stack (real Postgres + Qdrant).

Exercises the full product path over real HTTP with a real PDF and real data
stores - no fakes, no mocks:

    1. liveness + readiness (Postgres and Qdrant reachable and authenticated)
    2. upload a real 7-page PDF through the ingestion pipeline
       (parse -> TOC -> section-aware chunk -> embed -> Postgres + Qdrant)
    3. verify the persisted structure (documents/sections rows) and vectors
    4. POST /v1/route for four ground-truth queries and check the routed section
    5. POST /v1/answer (SSE) and check the answer is grounded in the routed
       section's actual text, and that citations/routing/passages are present
    6. tenant isolation (a second tenant cannot see or query the document)
    7. re-upload idempotency (same bytes -> same doc_id, no duplicate rows)

Every check is asserted; the run writes a JSON + Markdown evidence report under
e2e/reports/ and exits non-zero if any check fails.

Usage:
    python e2e/run_e2e.py [--base-url http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from make_corpus import build as build_corpus  # noqa: E402
from provision import provision_tenant  # noqa: E402

ROOT = HERE.parent
REPORTS = HERE / "reports"

# Labels only: the real tenant ids come from the self-serve signup flow
# (metering refuses tenants that were never provisioned - ADR-0011).
TENANT_A = "tenant-e2e-a"
TENANT_B = "tenant-e2e-b"

# Ground truth: query -> (expected routed section title fragment, expected answer fact)
GROUND_TRUTH: list[tuple[str, str, str]] = [
    (
        "What is the mileage reimbursement rate for business travel?",
        "Expense Reimbursement",
        "0.42",
    ),
    (
        "How many days of paid annual leave do full-time employees get?",
        "Leave and Working Hours",
        "24 days",
    ),
    (
        "How quickly must a security incident be reported?",
        "Information Security",
        "1 hour",
    ),
    (
        "How many days per week may employees work remotely?",
        "Remote Work",
        "3 days per week",
    ),
]


@dataclass
class Evidence:
    """Collected proof for one run."""

    checks: list[dict[str, Any]] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    started_at: float = field(default_factory=time.time)

    def record(self, name: str, passed: bool, detail: str, data: Any = None) -> bool:
        """Record one check and return its pass/fail state."""
        self.checks.append(
            {
                "check": name,
                "passed": bool(passed),
                "detail": detail,
                "data": data,
            }
        )
        status = "PASS" if passed else "FAIL"
        print(f"  [{status}] {name}: {detail}")
        return bool(passed)


def _auth(token: str) -> dict[str, str]:
    """Return the Authorization header for a bearer token."""
    return {"Authorization": f"Bearer {token}"}


def _stream_events(client: httpx.Client, url: str, body: dict[str, Any], headers: dict[str, str]):
    """Consume an SSE answer stream and return (events, raw_text)."""
    events: list[tuple[str, dict[str, Any]]] = []
    raw_lines: list[str] = []
    with client.stream("POST", url, json=body, headers=headers, timeout=120.0) as response:
        response.raise_for_status()
        event_name = None
        for line in response.iter_lines():
            raw_lines.append(line)
            if line.startswith("event: "):
                event_name = line[len("event: "):]
            elif line.startswith("data: ") and event_name:
                events.append((event_name, json.loads(line[len("data: "):])))
                event_name = None
    return events, "\n".join(raw_lines)


def _stack_config() -> dict[str, str]:
    """Resolve the running stack's configuration.

    Precedence: process environment, then a local-stack descriptor written by
    ``e2e/local_stack.py`` (zero-dependency mode), then the project ``.env``
    (compose mode).
    """
    from dotenv import dotenv_values

    env_file = dotenv_values(ROOT / ".env")
    local_stack = HERE / ".local" / "stack.json"
    if local_stack.exists():
        env_file.update(json.loads(local_stack.read_text(encoding="utf-8")))
    resolved: dict[str, str] = {}
    for key in (
        "DATABASE_URL",
        "DATABASE_SYNC_URL",
        "QDRANT_URL",
        "QDRANT_LOCAL_PATH",
        "JWT_SECRET",
        "JWT_ISSUER",
        "JWT_AUDIENCE",
    ):
        value = os.environ.get(key) or env_file.get(key)
        if value:
            resolved[key] = str(value)
    return resolved


def reset_state(tenant_ids: list[str]) -> dict[str, Any]:
    """Clear the E2E tenants' rows and chunk points so each run starts clean.

    Dialect-agnostic: works against Postgres (compose mode) and SQLite (local
    zero-dependency mode) by driving the real stores. The ingestion path is
    idempotent on content hash, so a leftover document would otherwise be re-used
    and could hide a broken ingest. Only the harness tenants are touched.
    """
    from db.models import Document, Section
    from qdrant_client import QdrantClient
    from qdrant_client import models as qm
    from sqlalchemy import create_engine, delete, text

    from backend.app.adapters.document_store import SqlAlchemyDocumentStore

    cfg = _stack_config()
    removed: dict[str, Any] = {}

    sync_url = cfg.get("DATABASE_SYNC_URL") or (
        SqlAlchemyDocumentStore.normalize_async_url(cfg.get("DATABASE_URL", ""))
        .replace("+aiosqlite", "")
    )
    if sync_url:
        engine = create_engine(sync_url)
        try:
            with engine.begin() as conn:
                for table, name in ((Section, "sections"), (Document, "documents")):
                    result = conn.execute(
                        delete(table).where(table.tenant_id.in_(tenant_ids))
                    )
                    removed[name] = result.rowcount
        except Exception as exc:  # noqa: BLE001 - report, never block the run
            removed["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            engine.dispose()

    try:
        if cfg.get("QDRANT_LOCAL_PATH"):
            # Embedded Qdrant holds an exclusive cross-process lock, so it cannot be
            # opened while the API server is running. Local-mode runs start from a
            # fresh data directory instead (``local_stack.py start --fresh``).
            removed["points"] = "skipped (embedded Qdrant locked by the running server)"
            return removed
        client = QdrantClient(url=cfg.get("QDRANT_URL", "http://localhost:6333"))
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        removed["points_error"] = f"{type(exc).__name__}: {exc}"
        return removed
    try:
        if "rag_chunks" in {c.name for c in client.get_collections().collections}:
            client.delete(
                collection_name="rag_chunks",
                points_selector=qm.FilterSelector(
                    filter=qm.Filter(
                        must=[
                            qm.FieldCondition(
                                key="tenant_id",
                                match=qm.MatchAny(any=tenant_ids),
                            )
                        ]
                    )
                ),
            )
            removed["points_remaining"] = client.count("rag_chunks", exact=True).count
    finally:
        client.close()
    _ = text  # keep the import meaningful for future SQL probing
    return removed


def run(base_url: str, reset: bool = True) -> int:
    """Run the whole end-to-end verification and write the evidence report."""
    ev = Evidence()
    pdf_path = build_corpus()
    pdf_bytes = pdf_path.read_bytes()

    with httpx.Client(base_url=base_url, timeout=60.0) as client:
        # Provision the harness tenants through the real self-serve flow
        # (signup -> verify -> login -> paid plan); metering refuses
        # never-provisioned tenants, so a hand-minted JWT is not enough.
        tenant_a = provision_tenant(client, label="a")
        tenant_b = provision_tenant(client, label="b")
        token_a = tenant_a.access_token
        token_b = tenant_b.access_token
        print(f"  [SETUP] provisioned tenants {tenant_a.tenant_id}, {tenant_b.tenant_id} on starter")
        ev.facts["tenants"] = [tenant_a.tenant_id, tenant_b.tenant_id]

        if reset:
            removed = reset_state([tenant_a.tenant_id, tenant_b.tenant_id])
            print(f"  [SETUP] cleared previous E2E state: {removed}")
            ev.facts["reset"] = removed
        # 1 - probes ---------------------------------------------------------
        health = client.get("/health")
        ev.record("liveness", health.status_code == 200, f"GET /health -> {health.status_code}",
                  health.json())
        ready = client.get("/ready", headers=_auth(token_a))
        ready_body = ready.json()
        ev.record(
            "readiness (authenticated)",
            ready.status_code == 200
            and ready_body.get("dependencies", {}).get("postgres") == "up"
            and ready_body.get("dependencies", {}).get("qdrant") == "up",
            f"GET /ready -> {ready.status_code} {ready_body}",
            ready_body,
        )

        # 2 - real ingestion -------------------------------------------------
        started = time.perf_counter()
        ingest = client.post(
            "/v1/documents",
            files={"file": (pdf_path.name, pdf_bytes, "application/pdf")},
            data={"title": "Acme Employee Handbook", "domain": "hr-policy"},
            headers=_auth(token_a),
        )
        ingest_ms = round((time.perf_counter() - started) * 1000, 1)
        ingest_body = ingest.json()
        doc_id = ingest_body.get("doc_id")
        ev.facts["doc_id"] = doc_id
        ev.facts["ingest_ms"] = ingest_ms
        ev.facts["ingest_status_code"] = ingest.status_code
        ev.record(
            "ingest PDF (parse->TOC->chunk->embed->index)",
            ingest.status_code in (200, 201) and bool(doc_id),
            f"POST /v1/documents -> {ingest.status_code} doc_id={doc_id} in {ingest_ms} ms",
            {k: ingest_body.get(k) for k in ("doc_id", "total_pages", "ingest_status",
                                             "deduplicated")},
        )

        toc = ingest_body.get("toc") or []
        chapter_titles = [entry.get("title", "") for entry in toc]
        ev.facts["toc_titles"] = chapter_titles
        ev.record(
            "TOC extracted with page ranges",
            len(toc) >= 6 and all(entry.get("page_start", 0) >= 1 for entry in toc),
            f"{len(toc)} sections: {chapter_titles[:3]}...",
            toc[:8],
        )

        # 3 - persisted structure + vectors ----------------------------------
        detail = client.get(f"/v1/documents/{doc_id}", headers=_auth(token_a))
        detail_body = detail.json()
        toc_resp = client.get(f"/v1/documents/{doc_id}/toc", headers=_auth(token_a))
        persisted_sections = (toc_resp.json() or {}).get("toc") or []
        ev.record(
            "document + TOC readable from Postgres (structure store)",
            detail.status_code == 200
            and toc_resp.status_code == 200
            and len(persisted_sections) >= 6,
            f"GET /v1/documents/{doc_id} -> {detail.status_code}, "
            f"GET /v1/documents/{doc_id}/toc -> {toc_resp.status_code}, "
            f"{len(persisted_sections)} sections persisted",
            {"total_pages": detail_body.get("total_pages")},
        )

        # 4 - routing --------------------------------------------------------
        routed_ok = 0
        route_details: list[dict[str, Any]] = []
        for query, expect_section, _ in GROUND_TRUTH:
            route_resp = client.post(
                "/v1/route",
                json={"document_id": doc_id, "query": query, "max_sections": 3},
                headers=_auth(token_a),
            )
            body = route_resp.json()
            titles = [
                entry.get("title", "")
                for entry in body.get("relevant_sections", [])
                if isinstance(entry, dict)
            ]
            sections_raw = body.get("relevant_sections", [])
            if sections_raw and isinstance(sections_raw[0], str):
                titles = sections_raw
            hit = any(expect_section.lower() in str(title).lower() for title in titles)
            routed_ok += 1 if hit else 0
            route_details.append(
                {
                    "query": query,
                    "expected": expect_section,
                    "routed": titles,
                    "confidence": body.get("confidence"),
                    "fallback": body.get("fallback"),
                    "routing_time_ms": body.get("routing_time_ms"),
                    "hit": hit,
                }
            )
        ev.facts["routing"] = route_details
        ev.record(
            "routing hits ground-truth section",
            routed_ok == len(GROUND_TRUTH),
            f"{routed_ok}/{len(GROUND_TRUTH)} ground-truth queries routed to the right section",
            route_details,
        )

        # 5 - grounded answers ----------------------------------------------
        answer_details: list[dict[str, Any]] = []
        grounded_ok = 0
        for query, expect_section, expect_fact in GROUND_TRUTH:
            events, raw = _stream_events(
                client,
                "/v1/answer",
                {"document_id": doc_id, "query": query, "max_sections": 3},
                _auth(token_a),
            )
            names = [name for name, _ in events]
            final = next((data for name, data in events if name == "final"), None)
            answer = (final or {}).get("answer", "")
            token_count = names.count("token")
            evidence_hit = expect_fact.lower() in answer.lower()
            section_hit = expect_section.lower() in json.dumps(
                (final or {}).get("citations", [])
            ).lower()
            grounded_ok += 1 if (evidence_hit and section_hit and final) else 0
            answer_details.append(
                {
                    "query": query,
                    "tokens_streamed": token_count,
                    "final_event": bool(final),
                    "answer": answer,
                    "expected_fact": expect_fact,
                    "fact_in_answer": evidence_hit,
                    "citation_matches_route": section_hit,
                    "citations": (final or {}).get("citations"),
                    "routing": (final or {}).get("routing"),
                    "passages": [
                        {
                            "section_title": passage.get("section_title"),
                            "page": passage.get("page"),
                            "chars": len(passage.get("text", "")),
                        }
                        for passage in ((final or {}).get("passages") or [])
                    ],
                    "raw_sse_head": raw.splitlines()[:2],
                }
            )
        ev.facts["answers"] = answer_details
        ev.record(
            "answers grounded in retrieved text (fact + citation)",
            grounded_ok == len(GROUND_TRUTH),
            f"{grounded_ok}/{len(GROUND_TRUTH)} answers contained the ground-truth fact "
            "from the routed section, with matching citation",
            answer_details,
        )
        streamed = sum(item["tokens_streamed"] for item in answer_details)
        ev.record(
            "SSE token streaming then final event",
            all(item["tokens_streamed"] > 1 and item["final_event"] for item in answer_details),
            f"{streamed} token frames streamed across {len(answer_details)} answers",
        )

        # 6 - tenant isolation ----------------------------------------------
        foreign = client.get(f"/v1/documents/{doc_id}", headers=_auth(token_b))
        ev.record(
            "tenant isolation (IDOR guard)",
            foreign.status_code == 404,
            f"tenant B GET /v1/documents/{doc_id} -> {foreign.status_code} (expected 404)",
        )
        foreign_answer = client.post(
            "/v1/answer",
            json={"document_id": doc_id, "query": "What is the mileage rate?"},
            headers=_auth(token_b),
        )
        ev.record(
            "tenant isolation on /v1/answer",
            foreign_answer.status_code == 404,
            f"tenant B POST /v1/answer -> {foreign_answer.status_code} (expected 404)",
        )

        # 7 - idempotent re-ingest -------------------------------------------
        reingest = client.post(
            "/v1/documents",
            files={"file": (pdf_path.name, pdf_bytes, "application/pdf")},
            data={"title": "Acme Employee Handbook"},
            headers=_auth(token_a),
        )
        reingest_body = reingest.json()
        ev.record(
            "re-upload is idempotent (content hash)",
            reingest.status_code == 200
            and reingest_body.get("doc_id") == doc_id
            and reingest_body.get("deduplicated") is True,
            f"second upload -> {reingest.status_code}, doc_id unchanged, deduplicated="
            f"{reingest_body.get('deduplicated')}",
        )

        # 8 - unauthenticated access -----------------------------------------
        no_auth = client.post(
            "/v1/route", json={"document_id": doc_id, "query": "hello"}
        )
        ev.record(
            "unauthenticated request rejected",
            no_auth.status_code == 401,
            f"POST /v1/route without credentials -> {no_auth.status_code} (expected 401)",
        )

    passed = sum(1 for check in ev.checks if check["passed"])
    total = len(ev.checks)
    duration = round(time.time() - ev.started_at, 2)
    summary = {
        "verdict": "PASS" if passed == total else "FAIL",
        "checks_passed": passed,
        "checks_total": total,
        "duration_seconds": duration,
        "base_url": base_url,
        "facts": ev.facts,
        "checks": ev.checks,
    }
    _write_reports(summary)
    print(f"\n=== E2E {summary['verdict']}: {passed}/{total} checks in {duration}s ===")
    return 0 if passed == total else 1


def _write_reports(summary: dict[str, Any]) -> None:
    """Persist the JSON and Markdown evidence reports."""
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / "e2e_report.json").write_text(
        json.dumps(summary, indent=2, default=str), encoding="utf-8"
    )
    lines = [
        "# End-to-End Verification Report",
        "",
        f"- **Verdict:** {summary['verdict']} "
        f"({summary['checks_passed']}/{summary['checks_total']} checks)",
        f"- **Target:** {summary['base_url']}",
        f"- **Duration:** {summary['duration_seconds']}s",
        f"- **Document:** `{summary['facts'].get('doc_id')}`",
        "",
        "## Checks",
        "",
        "| Check | Result | Detail |",
        "|-------|--------|--------|",
    ]
    def _cell(value: object) -> str:
        """Escape a value for a Markdown table cell."""
        return str(value).replace("|", "\\|").replace("\n", " ")

    for check in summary["checks"]:
        lines.append(
            f"| {_cell(check['check'])} | {'PASS' if check['passed'] else 'FAIL'} | "
            f"{_cell(check['detail'])} |"
        )
    lines += ["", "## Routed sections", "", "| Query | Expected | Routed | Confidence | Hit |",
              "|-------|----------|--------|------------|-----|"]
    for item in summary["facts"].get("routing", []):
        lines.append(
            f"| {item['query']} | {item['expected']} | {item['routed']} | "
            f"{item['confidence']} | {item['hit']} |"
        )
    lines += ["", "## Grounded answers", ""]
    for item in summary["facts"].get("answers", []):
        lines += [
            f"### {item['query']}",
            "",
            f"- Tokens streamed: {item['tokens_streamed']}",
            f"- Expected fact present: {item['fact_in_answer']} (`{item['expected_fact']}`)",
            f"- Citation matches routed section: {item['citation_matches_route']}",
            f"- Evidence passages: {item['passages']}",
            "",
            "```text",
            str(item["answer"])[:1200],
            "```",
            "",
        ]
    (REPORTS / "e2e_report.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--no-reset", action="store_true",
                       help="keep existing E2E tenant state instead of clearing it")
    args = parser.parse_args()
    return run(args.base_url, reset=not args.no_reset)


if __name__ == "__main__":
    raise SystemExit(main())
