"""Post-deploy smoke test: the checks a release must pass before traffic.

Deliberately shallow and fast (a few seconds): is the API up, are its dependencies
up, is the schema at the expected migration, can a new customer sign up and get a
key, does routing answer, and does the worker process a queued job? Deep behaviour
is covered by the test suite and ``signup_to_quota.py``.

Usage:
    python e2e/saas/smoke_test.py [--base-url URL] [--skip-worker]

Exit code 0 = every check passed.
"""

from __future__ import annotations

import argparse
import secrets
import sys
import time
from pathlib import Path

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_PDF = Path("e2e/fixtures/employee_handbook.pdf")

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    """Record and print one check."""
    CHECKS.append((name, ok, detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' — {detail}' if detail else ''}")


def run(base_url: str, *, skip_worker: bool) -> int:
    """Run the smoke suite.

    Args:
        base_url: API root.
        skip_worker: Skip the async-job check (no worker in this environment).

    Returns:
        0 when every check passed.
    """
    with httpx.Client(base_url=base_url, timeout=60.0) as client:
        health = client.get("/health")
        check("GET /health 200", health.status_code == 200, f"status={health.status_code}")
        check("health reports a version", bool(health.json().get("version"))
              if health.status_code == 200 else False)

        ready = client.get("/ready")
        check("GET /ready 200", ready.status_code == 200, ready.text[:120])

        metrics = client.get("/metrics")
        check("GET /metrics 200 (Prometheus)", metrics.status_code == 200)

        plans = client.get("/v1/plans")
        check(
            "plan catalogue is seeded",
            plans.status_code == 200 and len(plans.json()) >= 4,
            f"{len(plans.json()) if plans.status_code == 200 else 0} plans",
        )

        stamp = secrets.token_hex(3)
        email = f"smoke-{stamp}@example.com"
        password = f"smoke-{stamp}-long-password"
        signup = client.post(
            "/v1/auth/signup",
            json={"email": email, "password": password, "organization_name": f"Smoke {stamp}"},
        )
        check("signup 201", signup.status_code == 201, signup.text[:120])
        if signup.status_code != 201:
            return 1
        body = signup.json()
        token = body.get("verification_token") or ""
        if token:
            verified = client.post("/v1/auth/verify-email", json={"token": token})
            check("email verification 204", verified.status_code == 204)
        login = client.post("/v1/auth/login", json={"email": email, "password": password})
        check("login 200", login.status_code == 200)
        if login.status_code != 200:
            return 1
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

        key = client.post("/v1/api-keys", json={"name": "smoke"}, headers=headers)
        check("api key created", key.status_code == 201)
        if key.status_code != 201:
            return 1
        api_key = key.json()["api_key"]

        usage = client.get("/v1/usage", headers=headers)
        check(
            "usage endpoint reports the plan",
            usage.status_code == 200 and usage.json()["plan"]["id"] == "free",
        )

        # Upgrade through the fake provider so routing is allowed.
        client.post(
            "/v1/billing/dev/simulate",
            json={
                "tenant_id": body["tenant_id"],
                "event_type": "subscription.activated",
                "plan_id": "starter",
            },
            headers=headers,
        )
        plan = client.get("/v1/plan", headers=headers)
        check(
            "fake-provider webhook changed the plan",
            plan.status_code == 200 and plan.json()["id"] == "starter",
        )

        if DEFAULT_PDF.is_file():
            with DEFAULT_PDF.open("rb") as handle:
                upload = client.post(
                    "/v1/documents",
                    headers={"X-API-Key": api_key},
                    files={"file": (DEFAULT_PDF.name, handle.read(), "application/pdf")},
                )
            check("document ingestion 201", upload.status_code == 201, upload.text[:120])
            if upload.status_code == 201:
                doc_id = upload.json()["doc_id"]
                route = client.post(
                    "/v1/route",
                    headers={"X-API-Key": api_key},
                    json={"document_id": doc_id, "query": "What is the expense policy?"},
                )
                check("POST /v1/route 200", route.status_code == 200, route.text[:120])
                if route.status_code == 200:
                    payload = route.json()
                    check(
                        "route returns a scope",
                        "relevant_sections" in payload,
                        f"{len(payload.get('relevant_sections', []))} section(s), "
                        f"fallback={payload.get('fallback')}",
                    )
                if not skip_worker:
                    with DEFAULT_PDF.open("rb") as handle:
                        job = client.post(
                            "/v1/jobs",
                            headers={"X-API-Key": api_key},
                            files={"file": (DEFAULT_PDF.name, handle.read(), "application/pdf")},
                        )
                    check("async job accepted 202", job.status_code == 202, job.text[:120])
                    if job.status_code == 202:
                        job_id = job.json()["job_id"]
                        final = "queued"
                        for _ in range(60):
                            state = client.get(f"/v1/jobs/{job_id}", headers={"X-API-Key": api_key})
                            final = state.json().get("status", "unknown")
                            if final in {"succeeded", "failed"}:
                                break
                            time.sleep(1)
                        check("worker finished the job", final == "succeeded", f"status={final}")
        else:
            check("fixture PDF present", False, str(DEFAULT_PDF))

        # Tenant isolation spot check: no credentials must be a problem+json 401.
        unauth = client.post("/v1/route", json={"document_id": "doc_x", "query": "hi"})
        check(
            "unauthenticated /v1/route is a 401 problem",
            unauth.status_code == 401
            and unauth.headers["content-type"].startswith("application/problem+json"),
        )

    failed = [name for name, ok, _ in CHECKS if not ok]
    print(f"\n{len(CHECKS) - len(failed)}/{len(CHECKS)} checks passed")
    if failed:
        print("FAILED: " + ", ".join(failed), file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        Process exit code.
    """
    parser = argparse.ArgumentParser(description="Post-deploy smoke test")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--skip-worker", action="store_true")
    args = parser.parse_args(argv)
    print(f"smoke test against {args.base_url}")
    return run(args.base_url, skip_worker=args.skip_worker)


if __name__ == "__main__":
    sys.exit(main())
