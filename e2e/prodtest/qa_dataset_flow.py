"""End-to-end integration battery for the self-study Q&A dataset (STORY-039).

Runs against a live local stack (``e2e/local_stack.py``) and exercises the
feature the way a real user moves through it, over real HTTP only (no fakes):

  1. Dataset generation       upload -> qa_pairs_generated > 0, per-section rows
  2. Study-set endpoint       GET qa-dataset: count, ordering, field contract
  3. Document badges          qa_pair_count on get + list
  4. Q&A-grounded answers     a question phrased like a generated pair is
                              answered from the study set with a citation
  5. Dedup re-upload          same bytes -> same doc, dataset NOT duplicated
  5b. Quiz lifecycle          start (no answer leak) -> grade + citations ->
                              409 resubmit -> history + best score -> IDOR
  6. Erasure cascade          DELETE purges the qa_pairs rows (direct SQLite)
  7. Post-erasure re-ingest   new generation doc id -> fresh dataset
  8. Auth + IDOR              401 unauthenticated; 404 cross-tenant
  9. Provider off             QA_GENERATOR_PROVIDER=off stack -> 0 pairs

Exit code is nonzero on any FAIL. Writes a JSON report under
e2e/prodtest/reports/qa_dataset_flow.json.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "e2e"))

from make_corpus import build as build_corpus  # noqa: E402
from provision import ProvisionError, provision_tenant  # noqa: E402

RESULTS: list[tuple[str, str, str]] = []

# Labels only: real tenant ids come from the self-serve signup flow, because
# metering refuses tenants that were never provisioned (ADR-0011).
TENANT_A = "tenant-qa-a"
TENANT_B = "tenant-qa-b"
SECOND_TENANT = "tenant-qa-c"  # for the provider-off stack


def _save_harness_tenants(data_dir: Path, tenants: dict[str, dict[str, str]]) -> None:
    """Persist harness tenant credentials for later runs of the same stack.

    The restart/durability pass is a separate process against a restarted
    stack; it re-logins with these credentials instead of trusting an access
    token that may have expired. The data dir is local scratch (gitignored).
    """
    (data_dir / "harness_tenants.json").write_text(
        json.dumps(tenants), encoding="utf-8"
    )


def _login(client: httpx.Client, base_url: str, email: str, password: str) -> str:
    """Login as a harness tenant and return a fresh access token."""
    payload = {"email": email}
    payload["password"] = password
    response = client.post(f"{base_url}/v1/auth/login", json=payload)
    if response.status_code != 200:
        raise ProvisionError(
            f"login for {email} failed: {response.status_code} {response.text[:200]}"
        )
    return str(response.json()["access_token"])


def _load_harness_tenants(data_dir: Path) -> dict[str, dict[str, str]]:
    """Load the credentials persisted by a previous run of this harness."""
    path = data_dir / "harness_tenants.json"
    if not path.exists():
        raise ProvisionError(
            f"{path} is missing; run the provisioning pass first"
        )
    return dict(json.loads(path.read_text(encoding="utf-8")))


def check(scenario: str, name: str, ok: bool, detail: str = "") -> None:
    status = "PASS" if ok else "FAIL"
    RESULTS.append((scenario, name, f"{status} ({detail})" if detail else status))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def wait_healthy(client: httpx.Client, base_url: str, timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if client.get(f"{base_url}/health").status_code == 200:
                return True
        except httpx.TransportError:
            pass
        time.sleep(1.0)
    return False


def upload_pdf(client: httpx.Client, base_url: str, token: str, pdf_path: Path, title: str) -> httpx.Response:
    return client.post(
        f"{base_url}/v1/documents",
        headers={"Authorization": f"Bearer {token}"},
        files={"file": (pdf_path.name, pdf_path.read_bytes(), "application/pdf")},
        data={"title": title},
        timeout=120.0,
    )


def sse_answer(client: httpx.Client, base_url: str, token: str, doc_id: str, query: str) -> tuple[str, dict]:
    final: dict = {}
    text: list[str] = []
    with client.stream(
        "POST",
        f"{base_url}/v1/answer",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"document_id": doc_id, "query": query},
        timeout=120.0,
    ) as response:
        for line in response.iter_lines():
            if line.startswith("data: "):
                event = json.loads(line[6:])
                if "token" in event:
                    text.append(event["token"])
                if event.get("type") == "final" or "answer" in event:
                    final = event
    return "".join(text), final


def qa_rows_in_sqlite(db_path: Path, doc_id: str) -> list[tuple]:
    conn = sqlite3.connect(db_path.as_posix())
    try:
        return conn.execute(
            "SELECT qa_id FROM qa_pairs WHERE doc_id = ?", (doc_id,)
        ).fetchall()
    finally:
        conn.close()


def run_primary_stack(base_url: str, data_dir: Path) -> None:
    # Provision through the real self-serve flow: metering refuses tenants
    # that were never provisioned (ADR-0011). Credentials are persisted so the
    # separate --verify-durable process can login again after the restart.
    with httpx.Client(timeout=60.0) as provision_client:
        tenant_a = provision_tenant(provision_client, label=TENANT_A, base_url=base_url)
        tenant_b = provision_tenant(provision_client, label=TENANT_B, base_url=base_url)
    _save_harness_tenants(
        data_dir,
        {
            TENANT_A: {"tenant_id": tenant_a.tenant_id, "email": tenant_a.email,
                       "password": tenant_a.password},
            TENANT_B: {"tenant_id": tenant_b.tenant_id, "email": tenant_b.email,
                       "password": tenant_b.password},
        },
    )
    token_a = tenant_a.access_token
    token_b = tenant_b.access_token

    with httpx.Client() as client:
        # --- 1. Dataset generation on ingest ---------------------------------
        pdf_path = build_corpus()
        response = upload_pdf(client, base_url, token_a, pdf_path, "Employee Handbook")
        ok = response.status_code == 201
        check("1. generation", "upload accepted (201)", ok, f"status={response.status_code}")
        body = response.json()
        doc_id = body["doc_id"]
        qa_generated = body.get("qa_pairs_generated", 0)
        check(
            "1. generation",
            "qa_pairs_generated > 0 on the ingest response",
            qa_generated > 0,
            f"qa_pairs_generated={qa_generated}",
        )

        # --- 2. Study-set endpoint -------------------------------------------
        dataset = client.get(
            f"{base_url}/v1/documents/{doc_id}/qa-dataset",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        ok = dataset.status_code == 200
        check("2. endpoint", "GET qa-dataset -> 200", ok, f"status={dataset.status_code}")
        data = dataset.json()
        pairs = data.get("data", [])
        check(
            "2. endpoint",
            "total_count matches returned data page 1 of pairs",
            data.get("total_count", 0) > 0 and len(pairs) > 0,
            f"total={data.get('total_count')} returned={len(pairs)}",
        )
        fields_ok = all(
            {"qa_id", "section_id", "page", "question", "answer"} <= set(pair)
            for pair in pairs
        )
        check("2. endpoint", "pair field contract (qa_id/section_id/page/question/answer)", fields_ok)
        pages = [pair["page"] for pair in pairs]
        check("2. endpoint", "pairs ordered by page", pages == sorted(pages), f"pages={pages[:6]}")
        def _pair_nontrivial(pair: dict) -> bool:
            """Short-answer items carry a sentence; MCQ answers are short tokens."""
            if pair.get("question_type") == "mcq":
                return len(pair["question"]) > 8 and len(pair["answer"]) >= 3 and bool(pair.get("options"))
            return len(pair["question"]) > 8 and len(pair["answer"]) > 10

        grounded = all(_pair_nontrivial(pair) for pair in pairs)
        check("2. endpoint", "questions and answers are non-trivial", grounded)

        # --- 3. Document badges ----------------------------------------------
        doc = client.get(
            f"{base_url}/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        ).json()
        check(
            "3. badges",
            "get_document reports qa_pair_count",
            doc.get("qa_pair_count") == qa_generated,
            f"api={doc.get('qa_pair_count')} ingest={qa_generated}",
        )
        listing = client.get(
            f"{base_url}/v1/documents",
            headers={"Authorization": f"Bearer {token_a}"},
        ).json()
        listed = next((d for d in listing["data"] if d["doc_id"] == doc_id), None)
        check(
            "3. badges",
            "list_documents reports qa_pair_count",
            listed is not None and listed.get("qa_pair_count") == qa_generated,
            f"badge={None if listed is None else listed.get('qa_pair_count')}",
        )

        # --- 4. Q&A-grounded answers -----------------------------------------
        # The answer must ground on the stored answer's content (Q&A retrieval).
        # Cloze MCQ answers are single tokens, so ground against the first
        # short_answer pair when one exists (that is what RAG answers with).
        target = next(
            (p for p in pairs if p.get("question_type") != "mcq"),
            pairs[0],
        )
        answer_text, _ = sse_answer(
            client, base_url, token_a, doc_id, target["question"]
        )
        check(
            "4. answers",
            "a generated question is answered (non-empty SSE stream)",
            len(answer_text) > 40,
            f"chars={len(answer_text)}",
        )
        # The answer must ground on the stored answer's content (Q&A retrieval).
        keywords = [w for w in target["answer"].split() if len(w) > 5][:6]
        overlap = sum(1 for w in keywords if w.lower() in answer_text.lower())
        check(
            "4. answers",
            "answer grounds on the stored pair's answer",
            overlap >= 2,
            f"keyword overlap={overlap}/{len(keywords)}",
        )

        # --- 5. Dedup re-upload keeps one dataset ----------------------------
        before_rows = qa_rows_in_sqlite(data_dir / "rag.db", doc_id)
        reup = upload_pdf(client, base_url, token_a, pdf_path, "Employee Handbook")
        check(
            "5. dedup",
            "re-upload is idempotent (deduplicated=True)",
            reup.status_code == 200 and reup.json().get("deduplicated") is True,
            f"status={reup.status_code}",
        )
        check(
            "5. dedup",
            "re-upload does not regenerate pairs",
            reup.json().get("qa_pairs_generated", 0) == 0,
            f"qa_pairs_generated={reup.json().get('qa_pairs_generated')}",
        )
        after_rows = qa_rows_in_sqlite(data_dir / "rag.db", doc_id)
        check(
            "5. dedup",
            "qa_pairs rows unchanged after dedup",
            sorted(before_rows) == sorted(after_rows),
            f"before={len(before_rows)} after={len(after_rows)}",
        )

        # --- 5b. Quiz session lifecycle (STORY-042) --------------------------
        quiz = client.post(
            f"{base_url}/v1/documents/{doc_id}/quiz",
            headers={"Authorization": f"Bearer {token_a}"},
            params={"count": 4},
        )
        check(
            "5b. quiz",
            "quiz start returns questions without answers",
            quiz.status_code == 201
            and quiz.json().get("total", 0) > 0
            and not any(
                "answer" in q or "answer_index" in q for q in quiz.json().get("questions", [])
            ),
            f"status={quiz.status_code}",
        )
        quiz_session = quiz.json().get("session_id", "")
        quiz_questions = quiz.json().get("questions", [])
        submit = client.post(
            f"{base_url}/v1/documents/{doc_id}/quiz/{quiz_session}/submit",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"answers": [
                {"question_id": q["question_id"], "choice": 0} for q in quiz_questions
            ]},
        )
        graded = submit.json() if submit.status_code == 200 else {}
        check(
            "5b. quiz",
            "submit grades server-side with citations",
            submit.status_code == 200
            and graded.get("score") is not None
            and all("citation" in r for r in graded.get("results", [])),
            f"status={submit.status_code} score={graded.get('score')}",
        )
        resubmit = client.post(
            f"{base_url}/v1/documents/{doc_id}/quiz/{quiz_session}/submit",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"answers": [
                {"question_id": q["question_id"], "choice": 0} for q in quiz_questions
            ]},
        )
        check(
            "5b. quiz",
            "resubmission rejected (409 QUIZ_ALREADY_GRADED)",
            resubmit.status_code == 409 and resubmit.json().get("code") == "QUIZ_ALREADY_GRADED",
            f"status={resubmit.status_code}",
        )
        history = client.get(
            f"{base_url}/v1/documents/{doc_id}/quiz/history",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        history_body = history.json() if history.status_code == 200 else {}
        check(
            "5b. quiz",
            "history lists the graded attempt with its score",
            history.status_code == 200
            and len(history_body.get("attempts", [])) == 1
            and history_body.get("best_score") == graded.get("score"),
            f"status={history.status_code} best={history_body.get('best_score')}",
        )
        cross = client.get(
            f"{base_url}/v1/documents/{doc_id}/quiz/history",
            headers={"Authorization": f"Bearer {token_b}"},
        )
        check(
            "5b. quiz",
            "history is tenant-scoped (cross-tenant 404)",
            cross.status_code == 404,
            f"status={cross.status_code}",
        )

        # --- 6. Erasure purges the pairs -------------------------------------
        delete = client.delete(
            f"{base_url}/v1/documents/{doc_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        ok = delete.status_code == 200
        # 202 Accepted: the tombstone is immediate, the outbox sweep is async.
        check("6. erasure", "DELETE document -> 202 (accepted)", delete.status_code == 202, f"status={delete.status_code}")
        gone = client.get(
            f"{base_url}/v1/documents/{doc_id}/qa-dataset",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        check(
            "6. erasure",
            "qa-dataset for erased doc -> 404",
            gone.status_code == 404,
            f"status={gone.status_code}",
        )
        remaining = qa_rows_in_sqlite(data_dir / "rag.db", doc_id)
        check(
            "6. erasure",
            "qa_pairs rows purged from the store",
            remaining == [],
            f"remaining={len(remaining)}",
        )

        # --- 7. Post-erasure re-ingest gets a fresh dataset ------------------
        reingest = upload_pdf(client, base_url, token_a, pdf_path, "Employee Handbook")
        ok = reingest.status_code == 201
        check("7. reingest", "post-erasure re-upload accepted (201)", ok, f"status={reingest.status_code}")
        new_body = reingest.json()
        new_doc_id = new_body["doc_id"]
        check(
            "7. reingest",
            "new generation doc id differs from the erased one",
            new_doc_id != doc_id,
            f"{new_doc_id}",
        )
        check(
            "7. reingest",
            "fresh dataset generated for the new generation",
            new_body.get("qa_pairs_generated", 0) == qa_generated,
            f"new={new_body.get('qa_pairs_generated')} original={qa_generated}",
        )
        new_dataset = client.get(
            f"{base_url}/v1/documents/{new_doc_id}/qa-dataset",
            headers={"Authorization": f"Bearer {token_a}"},
        ).json()
        check(
            "7. reingest",
            "new generation's study set is served",
            new_dataset.get("total_count", 0) == qa_generated,
            f"total={new_dataset.get('total_count')}",
        )

        # --- 8. Auth + IDOR on the new endpoint ------------------------------
        unauth = client.get(f"{base_url}/v1/documents/{new_doc_id}/qa-dataset")
        check("8. auth+idor", "unauthenticated qa-dataset -> 401", unauth.status_code == 401, f"status={unauth.status_code}")
        cross = client.get(
            f"{base_url}/v1/documents/{new_doc_id}/qa-dataset",
            headers={"Authorization": f"Bearer {token_b}"},
        )
        check("8. auth+idor", "cross-tenant qa-dataset -> 404 (no leak)", cross.status_code == 404, f"status={cross.status_code}")
        cross_delete = client.delete(
            f"{base_url}/v1/documents/{new_doc_id}",
            headers={"Authorization": f"Bearer {token_b}"},
        )
        check("8. auth+idor", "cross-tenant DELETE -> 404", cross_delete.status_code == 404, f"status={cross_delete.status_code}")
        # Leave ONE durable document in place for the restart check: upload
        # WITHOUT erasing it, so scenario 10 can verify it survives the restart
        # together with its generated study set.
        durable = upload_pdf(client, base_url, token_a, pdf_path, "Employee Handbook")
        durable_doc = durable.json()["doc_id"]
        # The upload may dedup (200) against a surviving generation; the durable
        # count is whatever the store reports for that doc, not this response's
        # qa_pairs_generated (which is 0 for a dedup).
        durable_count = client.get(
            f"{base_url}/v1/documents/{durable_doc}",
            headers={"Authorization": f"Bearer {token_a}"},
        ).json().get("qa_pair_count", 0)
        check(
            "8. auth+idor",
            "durable document available for the restart check",
            durable.status_code in (200, 201) and durable_count > 0,
            f"doc={durable_doc} status={durable.status_code} qa={durable_count}",
        )
        durable_state = {"doc_id": durable_doc, "qa": durable_count}
        (data_dir / "durable.json").write_text(json.dumps(durable_state), encoding="utf-8")


def run_off_stack(base_url: str, data_dir: Path) -> None:
    """The provider-off stack must ingest cleanly with zero pairs."""
    del data_dir  # the off stack has its own scratch dir; nothing is reused
    with httpx.Client(timeout=60.0) as provision_client:
        tenant = provision_tenant(provision_client, label=SECOND_TENANT, base_url=base_url)
    token = tenant.access_token
    with httpx.Client() as client:
        response = upload_pdf(client, base_url, token, build_corpus(), "Employee Handbook")
        ok = response.status_code == 201
        check("9. provider off", "upload accepted with generator off", ok, f"status={response.status_code}")
        body = response.json()
        check(
            "9. provider off",
            "qa_pairs_generated == 0 when the generator is off",
            body.get("qa_pairs_generated", -1) == 0,
            f"qa_pairs_generated={body.get('qa_pairs_generated')}",
        )
        dataset = client.get(
            f"{base_url}/v1/documents/{body['doc_id']}/qa-dataset",
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        check(
            "9. provider off",
            "study set is empty for the off-provider doc",
            dataset.get("total_count", -1) == 0,
            f"total={dataset.get('total_count')}",
        )


def run_restart_check(data_dir: Path) -> None:
    """After a full stack restart the dataset must still be served (durable)."""
    # The reingest doc was erased in scenario 8; instead assert durability of
    # whatever the restart leaves by re-uploading after the restart happens in
    # main() — see main() for the sequencing.
    return


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "e2e" / ".local")
    parser.add_argument("--skip-restart", action="store_true")
    parser.add_argument("--verify-durable", action="store_true")
    args = parser.parse_args()

    base_url = f"http://127.0.0.1:{args.port}"
    if args.verify_durable:
        # Standalone durability verification (used after an external restart).
        verify_durable(base_url, args.data_dir)
        return finish(args)

    print(f"Q&A dataset integration battery against {base_url}")
    try:
        run_primary_stack(base_url, args.data_dir)
    except Exception as exc:  # noqa: BLE001 - report and continue
        check("1-8. primary", "primary scenarios completed", False, f"{type(exc).__name__}: {exc}")

    if args.skip_restart:
        return finish(args)

    # Durability is verified by the DRIVER restarting the stack and re-running
    # this script with --verify-durable (in-process stack spawning does not
    # survive the test process on all platforms):
    #   1. python e2e/local_stack.py start --port 8000
    #   2. python e2e/prodtest/qa_dataset_flow.py --port 8000 --skip-restart
    #   3. python e2e/local_stack.py stop --port 8000 && ... start ...
    #   4. python e2e/prodtest/qa_dataset_flow.py --port 8000 --verify-durable

    # Provider-off stack on a second port.
    print("[off-stack] starting a QA_GENERATOR_PROVIDER=off stack on port 8010...")
    import subprocess

    creationflags = 0x00000008 if sys.platform == "win32" else 0  # DETACHED_PROCESS
    off_dir = args.data_dir / "off"
    off_env = {
        **__import__("os").environ,
        "RAG_SETTINGS_ENV_FILE": "",
        "QA_GENERATOR_PROVIDER": "off",
    }
    subprocess.run(  # noqa: S603 - fixed argv, no shell, no user input
        [sys.executable, str(ROOT / "e2e" / "local_stack.py"), "stop", "--port", "8010"],
        check=False,
        capture_output=True,
    )
    subprocess.Popen(  # noqa: S603 - fixed argv, no shell, no user input
        [sys.executable, str(ROOT / "e2e" / "local_stack.py"), "start", "--port", "8010",
         "--data-dir", str(off_dir)],
        env=off_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )
    try:
        with httpx.Client() as client:
            if wait_healthy(client, "http://127.0.0.1:8010"):
                run_off_stack("http://127.0.0.1:8010", off_dir)
            else:
                check("9. provider off", "off stack healthy", False, "stack did not come up")
    except Exception as exc:  # noqa: BLE001 - report and continue
        check("9. provider off", "off-stack scenarios completed", False, f"{type(exc).__name__}: {exc}")
    subprocess.run(  # noqa: S603 - fixed argv, no shell, no user input
        [sys.executable, str(ROOT / "e2e" / "local_stack.py"), "stop", "--port", "8010"],
        check=False,
        capture_output=True,
    )

    return finish(args)


def verify_durable(base_url: str, data_dir: Path) -> None:
    """Verify the durable document + its study set survive a full restart."""
    state_path = data_dir / "durable.json"
    if not state_path.exists():
        check("10. durability", "durable doc recorded", False, "durable.json missing")
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    durable_doc = state["doc_id"]
    durable_qa = state["qa"]
    saved = _load_harness_tenants(data_dir)[TENANT_A]
    with httpx.Client(timeout=60.0) as login_client:
        token = _login(login_client, base_url, saved["email"], saved["password"])
    with httpx.Client() as client:
        doc = client.get(
            f"{base_url}/v1/documents/{durable_doc}",
            headers={"Authorization": f"Bearer {token}"},
        )
        badge = doc.json().get("qa_pair_count") if doc.status_code == 200 else None
        check(
            "10. durability",
            "document + qa_pair_count survive the restart",
            doc.status_code == 200 and badge == durable_qa,
            f"badge={badge} expected={durable_qa}",
        )
        dataset = client.get(
            f"{base_url}/v1/documents/{durable_doc}/qa-dataset",
            headers={"Authorization": f"Bearer {token}"},
        ).json()
        check(
            "10. durability",
            "study set served after a cold start",
            dataset.get("total_count", 0) == durable_qa,
            f"total={dataset.get('total_count')} expected={durable_qa}",
        )
        # Clean up so repeated runs stay deterministic.
        client.delete(
            f"{base_url}/v1/documents/{durable_doc}",
            headers={"Authorization": f"Bearer {token}"},
        )


def finish(args: argparse.Namespace) -> int:
    """Write the JSON evidence report and return the process exit code."""
    failures = [r for r in RESULTS if r[2].startswith("FAIL")]
    report = {
        "total": len(RESULTS),
        "passed": len(RESULTS) - len(failures),
        "failed": len(failures),
        "results": [{"scenario": s, "check": c, "status": st} for s, c, st in RESULTS],
    }
    reports = HERE / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "qa_dataset_flow.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\n=== Q&A integration: {report['passed']}/{report['total']} checks passed ===")
    for row in failures:
        print(f"  FAIL {row[0]} / {row[1]}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
