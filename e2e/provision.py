"""Provision harness tenants through the real self-serve API path.

The SaaS metering layer (ADR-0011) refuses any data-plane call from a tenant
that has no organization/plan row (``unknown_tenant``), so a hand-minted JWT is
not enough to drive the live harnesses. Every harness entry point therefore
creates its tenants the way a customer would: ``POST /v1/auth/signup`` ->
``POST /v1/auth/verify-email`` -> ``POST /v1/auth/login`` -> activate a paid
plan through ``POST /v1/billing/dev/simulate`` (the fake provider; refused
unless ``BILLING_PROVIDER=fake``). The returned access token is a real token
minted by the identity stack, so the harnesses exercise the same auth path as
production clients.

Usage:
    from provision import provision_tenant

    tenant_id, token = provision_tenant(client, label="a")
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any

import httpx

__all__ = ["ProvisionedTenant", "provision_tenant", "ProvisionError", "DEFAULT_HARNESS_PLAN"]


@dataclass(frozen=True)
class ProvisionedTenant:
    """A tenant created through the self-serve flow.

    ``email``/``password`` are kept so a later process (the restart/durability
    passes) can login again for a fresh access token.
    """

    tenant_id: str
    email: str
    password: str
    access_token: str

    def bearer(self) -> dict[str, str]:
        """Return the Authorization header for the current access token."""
        return {"Authorization": f"Bearer {self.access_token}"}

    def bearer_value(self) -> str:
        """Return the raw header value (``Bearer <credential>``)."""
        return f"Bearer {self.access_token}"

DEFAULT_HARNESS_PLAN = "starter"
"""A paid plan with generous included routing/answer allowances.

``free`` includes zero routing calls, which would 429 the routing checks; the
harnesses need a routing-capable plan and ``starter`` is the cheapest one.
"""


class ProvisionError(RuntimeError):
    """A step of tenant provisioning failed."""


def _expect(response: httpx.Response, status: int, step: str) -> dict[str, Any]:
    """Assert a status code and return the JSON body (empty dict for 204)."""
    if response.status_code != status:
        raise ProvisionError(
            f"{step}: expected {status}, got {response.status_code}: {response.text[:300]}"
        )
    if response.status_code == 204 or not response.content:
        return {}
    return dict(response.json())


def provision_tenant(
    client: httpx.Client,
    *,
    label: str,
    plan_id: str = DEFAULT_HARNESS_PLAN,
    base_url: str = "",
) -> ProvisionedTenant:
    """Create a tenant through the self-serve flow and return its handles.

    Args:
        client: An ``httpx.Client`` bound to the running API.
        label: Short name used in the email/organization (keeps runs apart).
        plan_id: Plan to activate through the fake-provider webhook.
        base_url: Root URL of the API (only needed when ``client`` is not
            already bound to one).

    Returns:
        A :class:`ProvisionedTenant` carrying the ids, the credentials and a
        real login access token.

    Raises:
        ProvisionError: When any step fails or the plan does not apply.
    """
    stamp = uuid.uuid4().hex[:8]
    email = f"e2e-{label}-{stamp}@example.com"
    password = f"e2e-{label}-{stamp}-long-password"
    signup = _expect(
        client.post(
            f"{base_url}/v1/auth/signup",
            json={
                "email": email,
                "password": password,
                "organization_name": f"E2E {label}",
            },
        ),
        201,
        "signup",
    )
    tenant_id = str(signup["tenant_id"])
    verification = str(signup.get("verification_token") or "")
    if verification:
        _expect(
            client.post(
                f"{base_url}/v1/auth/verify-email",
                json={"token": verification},
            ),
            204,
            "verify-email",
        )
    login = _expect(
        client.post(
            f"{base_url}/v1/auth/login",
            json={"email": email, "password": password},
        ),
        200,
        "login",
    )
    access = str(login["access_token"])
    headers = {"Authorization": f"Bearer {access}"}
    _expect(
        client.post(
            f"{base_url}/v1/billing/dev/simulate",
            json={
                "tenant_id": tenant_id,
                "event_type": "subscription.activated",
                "plan_id": plan_id,
            },
            headers=headers,
        ),
        202,
        "activate-plan",
    )
    # The webhook handler applies the plan synchronously, but poll briefly so a
    # slow store can never turn into a flaky 429 one request later.
    deadline = time.time() + 10.0
    while time.time() < deadline:
        plan = client.get(f"{base_url}/v1/plan", headers=headers)
        if plan.status_code == 200 and plan.json().get("id") == plan_id:
            return ProvisionedTenant(
                tenant_id=tenant_id,
                email=email,
                password=password,
                access_token=access,
            )
        time.sleep(0.1)
    raise ProvisionError(f"plan {plan_id} did not apply to tenant {tenant_id}")
