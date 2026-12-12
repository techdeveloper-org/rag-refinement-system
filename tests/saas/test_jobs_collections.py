"""Async ingestion jobs, collections, webhook SSRF guard and cross-tenant isolation."""

from __future__ import annotations

import asyncio
import dataclasses
import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.app.accounts.store import AccountsStore
from backend.app.jobs.queue import JobQueue
from backend.app.jobs.webhook import is_safe_webhook_url
from backend.app.jobs.worker import Worker


@dataclasses.dataclass
class _Outcome:
    """Minimal stand-in for ``IngestOutcome``."""

    doc_id: str
    page_count: int = 3
    toc: tuple[object, ...] = ()


class _FakeIngestor:
    """Deterministic ingestor: succeeds unless ``fail`` is set."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0

    async def ingest_document(self, **_: object) -> _Outcome:
        """Return a fake outcome (or raise)."""
        self.calls += 1
        if self.fail:
            raise RuntimeError("simulated pipeline failure")
        return _Outcome(doc_id="doc_fake_1")


class TestJobQueue:
    """Queue semantics: claim once, retry, then fail visibly."""

    def test_enqueue_and_claim(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        spool = tmp_path / "upload.pdf"
        spool.write_bytes(b"%PDF-1.4 fake")
        queue = JobQueue(store)
        job = queue.enqueue(
            tenant_id=tenant["tenant_id"],
            filename="upload.pdf",
            payload_ref=str(spool),
        )
        claimed = queue.claim("worker-1")
        assert claimed is not None
        assert claimed.job_id == job.job_id
        assert claimed.status == "running"
        assert claimed.attempts == 1
        # A second claim finds nothing: the row is no longer queued.
        assert queue.claim("worker-2") is None

    def test_idempotency_key_reuses_the_job(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        queue = JobQueue(store)
        payload_ref = str(tmp_path / "a.pdf")
        first = queue.enqueue(
            tenant_id=tenant["tenant_id"],
            filename="a.pdf",
            payload_ref=payload_ref,
            idempotency_key="same-upload",
        )
        second = queue.enqueue(
            tenant_id=tenant["tenant_id"],
            filename="a.pdf",
            payload_ref=payload_ref,
            idempotency_key="same-upload",
        )
        assert first.job_id == second.job_id

    def test_failure_retries_then_fails(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        queue = JobQueue(store)
        job = queue.enqueue(
            tenant_id=tenant["tenant_id"], filename="a.pdf", payload_ref=tmp_path / "a.pdf"  # noqa: S108 - pytest tmp dir
        )
        # ``attempts`` only advances when the job is actually claimed, which is
        # what a real worker does before running it.
        statuses = []
        for _ in range(3):
            assert queue.claim("w1") is not None
            statuses.append(queue.fail(job.job_id, "boom"))
        assert statuses[0] == "queued"
        assert statuses[1] == "queued"
        assert statuses[2] == "failed"

    def test_cancel_is_tenant_scoped(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        queue = JobQueue(store)
        job = queue.enqueue(
            tenant_id=tenant["tenant_id"], filename="a.pdf", payload_ref=tmp_path / "a.pdf"  # noqa: S108 - pytest tmp dir
        )
        assert queue.cancel("tn_other", job.job_id) is False
        assert queue.cancel(tenant["tenant_id"], job.job_id) is True


class TestWorker:
    """The worker processes a claimed job and reports the result."""

    def test_worker_succeeds(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        spool = tmp_path / "doc.pdf"
        spool.write_bytes(b"%PDF-1.4 fake")
        queue = JobQueue(store)
        job = queue.enqueue(
            tenant_id=tenant["tenant_id"], filename="doc.pdf", payload_ref=str(spool)
        )
        worker = Worker(queue, _FakeIngestor(), worker_id="w1")
        claimed = queue.claim("w1")
        assert claimed is not None
        status = asyncio.run(worker.process(claimed))
        assert status == "succeeded"
        finished = queue.get(tenant["tenant_id"], job.job_id)
        assert finished.status == "succeeded"
        assert finished.progress == 100
        assert finished.result["doc_id"] == "doc_fake_1"

    def test_worker_failure_marks_the_job(
        self, store: AccountsStore, tenant: dict[str, str], tmp_path
    ) -> None:
        spool = tmp_path / "doc.pdf"
        spool.write_bytes(b"%PDF-1.4 fake")
        queue = JobQueue(store)
        job = queue.enqueue(
            tenant_id=tenant["tenant_id"], filename="doc.pdf", payload_ref=str(spool)
        )
        worker = Worker(queue, _FakeIngestor(fail=True), worker_id="w1")
        claimed = queue.claim("w1")
        assert claimed is not None
        status = asyncio.run(worker.process(claimed))
        assert status == "queued"  # retried, not failed, on the first attempt
        row = queue.get(tenant["tenant_id"], job.job_id)
        assert row.error is not None
        assert "simulated pipeline failure" in row.error


class TestJobApi:
    """The HTTP surface enforces auth, size and tenant scope."""

    def test_upload_requires_auth(self, client: TestClient) -> None:
        response = client.post(
            "/v1/jobs", files={"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}
        )
        assert response.status_code == 401

    def test_rejects_unsupported_type(
        self, client: TestClient, account_service, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.app.main import create_app
        from backend.app.security.auth import Principal, PrincipalKind, require_principal

        headers = {"X-API-Key": "rk_live_test_value"}
        app = create_app()
        app.dependency_overrides[require_principal] = lambda: Principal(
            tenant_id="tn_test", subject="key_test", kind=PrincipalKind.API_KEY
        )
        test_client = TestClient(app)
        response = test_client.post(
            "/v1/jobs",
            headers=headers,
            files={"file": ("notes.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 415

    def test_unknown_job_is_404(
        self, client: TestClient, account_service, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from backend.app.main import create_app
        from backend.app.security.auth import Principal, PrincipalKind, require_principal

        app = create_app()
        app.dependency_overrides[require_principal] = lambda: Principal(
            tenant_id="tn_test", subject="key_test", kind=PrincipalKind.API_KEY
        )
        response = TestClient(app).get("/v1/jobs/job_missing")
        assert response.status_code == 404


class TestCollections:
    """Collections group documents and are tenant-scoped."""

    def test_create_list_add_and_delete(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        created = client.post(
            "/v1/collections",
            json={"name": "contracts", "description": "vendor contracts"},
            headers=auth_headers,
        )
        assert created.status_code == 201, created.text
        collection_id = created.json()["collection_id"]
        duplicate = client.post(
            "/v1/collections", json={"name": "contracts"}, headers=auth_headers
        )
        assert duplicate.status_code == 409

        added = client.post(
            f"/v1/collections/{collection_id}/documents",
            json={"document_ids": ["doc_a", "doc_b"]},
            headers=auth_headers,
        )
        assert added.status_code == 204

        listed = client.get("/v1/collections", headers=auth_headers).json()
        assert listed[0]["document_count"] == 2

        removed = client.delete(
            f"/v1/collections/{collection_id}/documents/doc_a", headers=auth_headers
        )
        assert removed.status_code == 204
        assert client.get("/v1/collections", headers=auth_headers).json()[0][
            "document_count"
        ] == 1

        deleted = client.delete(f"/v1/collections/{collection_id}", headers=auth_headers)
        assert deleted.status_code == 204

    def test_unknown_collection_is_404(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/collections/col_missing/documents",
            json={"document_ids": ["doc_a"]},
            headers=auth_headers,
        )
        assert response.status_code == 404


class TestCrossTenantIsolation:
    """Rule R8: tenant A must get 404/403 on every tenant B resource."""

    def _second_tenant(self, client: TestClient) -> dict[str, str]:
        signup = client.post(
            "/v1/auth/signup",
            json={
                "email": "other@example.com",
                "password": "another-long-password",
                "organization_name": "Other Co",
            },
        ).json()
        client.post("/v1/auth/verify-email", json={"token": signup["verification_token"]})
        login = client.post(
            "/v1/auth/login",
            json={"email": "other@example.com", "password": "another-long-password"},
        ).json()
        return {
            "tenant_id": signup["tenant_id"],
            "headers": {"Authorization": f"Bearer {login['access_token']}"},
        }

    def test_api_key_of_another_tenant_cannot_be_revoked(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        created = client.post(
            "/v1/api-keys", json={"name": "mine"}, headers=auth_headers
        ).json()
        other = self._second_tenant(client)
        response = client.delete(
            f"/v1/api-keys/{created['key']['key_id']}", headers=other["headers"]
        )
        assert response.status_code == 404

    def test_keys_are_not_listed_across_tenants(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        client.post("/v1/api-keys", json={"name": "mine"}, headers=auth_headers)
        other = self._second_tenant(client)
        assert client.get("/v1/api-keys", headers=other["headers"]).json() == []

    def test_collection_of_another_tenant_is_invisible(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        created = client.post(
            "/v1/collections", json={"name": "private"}, headers=auth_headers
        ).json()
        other = self._second_tenant(client)
        assert client.get("/v1/collections", headers=other["headers"]).json() == []
        response = client.delete(
            f"/v1/collections/{created['collection_id']}", headers=other["headers"]
        )
        assert response.status_code == 404

    def test_job_of_another_tenant_is_invisible(
        self, client: TestClient, account_service, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        from backend.app.jobs.queue import get_job_queue
        from backend.app.main import create_app
        from backend.app.security.auth import Principal, PrincipalKind, require_principal

        job = get_job_queue().enqueue(
            tenant_id="tn_owner", filename="a.pdf", payload_ref=tmp_path / "a.pdf"  # noqa: S108 - pytest tmp dir
        )
        app = create_app()
        app.dependency_overrides[require_principal] = lambda: Principal(
            tenant_id="tn_intruder", subject="key_x", kind=PrincipalKind.API_KEY
        )
        response = TestClient(app).get(f"/v1/jobs/{job.job_id}")
        assert response.status_code == 404

    def test_usage_and_plan_are_per_tenant(
        self, client: TestClient, auth_headers: dict[str, str], quota_service
    ) -> None:
        other = self._second_tenant(client)
        mine = client.get("/v1/usage", headers=auth_headers).json()
        theirs = client.get("/v1/usage", headers=other["headers"]).json()
        assert mine["documents_used"] == 0
        assert theirs["documents_used"] == 0
        assert mine["plan"]["id"] == theirs["plan"]["id"] == "free"


class TestWebhookSsrfGuard:
    """Tenant-supplied webhook URLs may not touch the internal network."""

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/hook",
            "http://localhost/hook",
            "http://169.254.169.254/latest/meta-data",
            "http://10.0.0.5/hook",
            "http://192.168.1.10/hook",
            "file:///etc/passwd",
            "ftp://example.com/hook",
            "http://user:pass@example.com/hook",
            "http://[::1]/hook",
        ],
    )
    def test_blocked_urls(self, url: str) -> None:
        assert is_safe_webhook_url(url) is False

    def test_public_url_is_allowed(self) -> None:
        assert is_safe_webhook_url("https://example.com/hook") is True


def test_job_response_shape(tmp_path) -> None:
    """``JobRecord.to_dict`` is the documented API shape."""
    from backend.app.jobs.queue import JobRecord

    record = JobRecord(
        job_id="job_1",
        tenant_id="tn_1",
        status="queued",
        progress=0,
        stage=None,
        doc_id=None,
        filename="a.pdf",
        error=None,
        attempts=0,
        created_at=__import__("datetime").datetime.now(__import__("datetime").UTC),
        finished_at=None,
        result=None,
    )
    payload = json.loads(json.dumps(record.to_dict()))
    assert payload["job_id"] == "job_1"
    assert payload["status"] == "queued"


class TestWorkerEntryPoint:
    """``python -m backend.worker`` wiring (used by `make smoke` and CI)."""

    def test_drain_mode_processes_the_queue_then_exits(
        self, store: Any, quota_service: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from backend.worker.__main__ import main as worker_main

        assert worker_main(["--drain", "--poll", "0", "--log-level", "WARNING"]) == 0
        assert "drained" in capsys.readouterr().out

    def test_an_invalid_log_level_falls_back_to_info(self, store: Any) -> None:
        from backend.worker.__main__ import main as worker_main

        assert worker_main(["--drain", "--poll", "0", "--log-level", "not-a-level"]) == 0
