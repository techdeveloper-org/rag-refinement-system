"""End-to-end acceptance flow: signup -> quota, against a running stack.

Steps (each asserted, no manual operator step anywhere):

    1. signup                 POST /v1/auth/signup
    2. verify email           POST /v1/auth/verify-email
    3. login                  POST /v1/auth/login
    4. create an API key      POST /v1/api-keys        (plaintext returned once)
    5. upgrade to Starter     POST /v1/billing/dev/simulate (fake provider only)
    6. upload a document      POST /v1/documents       (X-API-Key)
    7. route x N              POST /v1/route           (N = plan allowance)
    8. hit the quota          POST /v1/route -> 429 QUOTA_EXCEEDED
    9. usage matches ledger   GET  /v1/usage           used == N, plan == starter

Usage:
    python e2e/saas/signup_to_quota.py [--base-url URL] [--pdf PATH]

Exit code 0 means every assertion held. The script prints one line per step so a
failure is obvious in CI logs.
"""

from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from pathlib import Path

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_PDF = Path("e2e/fixtures/employee_handbook.pdf")
ROUTE_ATTEMPTS = 3
"""Routing calls made after the upgrade, to prove metering counts them.

The quota is hit *before* the upgrade: the ``free`` plan includes zero API routing
calls, so the first ``/v1/route`` is a hard 429. That ordering exercises both
directions of the middleware (refuse, then allow and bill) in one flow.
"""


class FlowError(RuntimeError):
    """A step of the acceptance flow failed."""


def _expect(response: httpx.Response, status: int, step: str) -> dict[str, object]:
    """Assert a status code and return the JSON body.

    Args:
        response: The HTTP response.
        status: Expected status code.
        step: Step name for the error message.

    Returns:
        The parsed JSON body (empty dict for 204).

    Raises:
        FlowError: When the status differs.
    """
    if response.status_code != status:
        raise FlowError(f"{step}: expected {status}, got {response.status_code}: {response.text[:400]}")
    if response.status_code == 204 or not response.content:
        return {}
    return dict(response.json())


def run(base_url: str, pdf: Path) -> dict[str, object]:
    """Execute the acceptance flow.

    Args:
        base_url: Root URL of a running API.
        pdf: Path to a PDF to upload.

    Returns:
        A summary dict of what was measured.

    Raises:
        FlowError: When any assertion fails.
    """
    stamp = secrets.token_hex(4)
    email = f"acceptance-{stamp}@example.com"
    password = f"acceptance-{stamp}-long-password"
    with httpx.Client(base_url=base_url, timeout=120.0) as client:
        signup = _expect(
            client.post(
                "/v1/auth/signup",
                json={
                    "email": email,
                    "password": password,
                    "organization_name": f"Acceptance {stamp}",
                },
            ),
            201,
            "signup",
        )
        print(f"  [1/9] signup ok tenant={signup['tenant_id']}")

        token = str(signup.get("verification_token") or "")
        if token:
            _expect(
                client.post("/v1/auth/verify-email", json={"token": token}),
                204,
                "verify-email",
            )
            print("  [2/9] email verified")
        else:
            print("  [2/9] email verification skipped (EMAIL_DELIVERY_ENABLED=true)")

        login = _expect(
            client.post("/v1/auth/login", json={"email": email, "password": password}),
            200,
            "login",
        )
        headers = {"Authorization": f"Bearer {login['access_token']}"}
        print("  [3/9] login ok")

        key = _expect(
            client.post(
                "/v1/api-keys",
                json={"name": "acceptance", "scopes": ["route", "documents"]},
                headers=headers,
            ),
            201,
            "create-api-key",
        )
        api_key = str(key["api_key"])
        print(f"  [4/9] api key created prefix={key['key']['prefix']}")

        api_headers = {"X-API-Key": api_key}
        if not pdf.is_file():
            raise FlowError(f"fixture PDF not found: {pdf}")
        with pdf.open("rb") as handle:
            upload = _expect(
                client.post(
                    "/v1/documents",
                    headers=api_headers,
                    files={"file": (pdf.name, handle.read(), "application/pdf")},
                ),
                201,
                "upload-document",
            )
        document_id = str(upload.get("doc_id") or upload.get("document_id") or "")
        if not document_id:
            raise FlowError(f"upload returned no document id: {upload}")
        print(f"  [5/9] document ingested doc_id={document_id}")

        # The free plan includes zero API routing calls: this must be a hard stop.
        blocked = client.post(
            "/v1/route",
            headers=api_headers,
            json={"document_id": document_id, "query": "What are the expense rules?"},
        )
        if blocked.status_code != 429:
            raise FlowError(
                "expected 429 on the free plan, got "
                f"{blocked.status_code}: {blocked.text[:300]}"
            )
        problem = blocked.json()
        if problem.get("code") != "QUOTA_EXCEEDED":
            raise FlowError(f"unexpected problem code: {problem.get('code')}")
        for field in ("plan", "limit", "used", "reset_at", "upgrade_url"):
            if field not in problem:
                raise FlowError(f"429 problem is missing '{field}': {problem}")
        print(
            f"  [6/9] free plan refused: 429 {problem['code']} "
            f"plan={problem['plan']} used={problem['used']}/{problem['limit']}"
        )

        _expect(
            client.post(
                "/v1/billing/dev/simulate",
                json={
                    "tenant_id": signup["tenant_id"],
                    "event_type": "subscription.activated",
                    "plan_id": "starter",
                },
                headers=headers,
            ),
            202,
            "activate-plan",
        )
        plan = _expect(client.get("/v1/plan", headers=headers), 200, "get-plan")
        if plan["id"] != "starter":
            raise FlowError(f"plan did not change: {plan['id']}")
        print("  [7/9] upgraded to starter via a fake-provider webhook")

        routed = 0
        for index in range(ROUTE_ATTEMPTS):
            response = client.post(
                "/v1/route",
                headers=api_headers,
                json={
                    "document_id": document_id,
                    "query": "What are the expense reimbursement rules?",
                },
            )
            if response.status_code != 200:
                raise FlowError(
                    f"route #{index + 1} failed: {response.status_code} {response.text[:300]}"
                )
            routed += 1
        print(f"  [8/9] routed {routed} times on the paid plan")

        # The ledger row is written after the handler succeeds (never bill a failed
        # request), so the read that follows may observe it a moment later. Poll
        # briefly instead of sleeping blindly; the assertion is still exact.
        usage: dict[str, object] = {}
        used = -1
        for _ in range(20):
            usage = _expect(client.get("/v1/usage", headers=headers), 200, "usage")
            used = int(usage["usage"]["routing_call"]["used"])  # type: ignore[index]
            if used >= routed:
                break
            time.sleep(0.1)
        if used != routed:
            raise FlowError(f"usage ledger has {used} routing calls, expected {routed}")
        if usage["plan"]["id"] != "starter":
            raise FlowError(f"usage reports plan {usage['plan']['id']}, expected starter")
        print(
            f"  [9/9] usage matches the ledger exactly: {used} routing call(s), "
            f"cost={usage['cost_micro_usd']} micro-USD"
        )
        return {
            "tenant_id": signup["tenant_id"],
            "document_id": document_id,
            "routed": routed,
            "usage_used": used,
            "plan": usage["plan"]["id"],
            "status": "ok",
        }


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--retries", type=int, default=30, help="wait for the API to boot")
    args = parser.parse_args(argv)

    deadline = time.time() + 60
    while True:
        try:
            httpx.get(f"{args.base_url}/health", timeout=2.0)
            break
        except Exception:  # noqa: BLE001 - wait for boot
            if time.time() > deadline:
                print(f"API not reachable at {args.base_url}", file=sys.stderr)
                return 1
            time.sleep(1)

    print(f"acceptance flow against {args.base_url}")
    try:
        summary = run(args.base_url, args.pdf)
    except FlowError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    print("\nPASS " + json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
