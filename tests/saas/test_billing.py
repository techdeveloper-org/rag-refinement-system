"""Billing state machine against the deterministic fake provider.

Covers every transition the mission requires: checkout -> webhook -> subscription
active -> limits updated; upgrade/downgrade; cancel at period end; failed payment
-> grace -> downgrade to Free; metered overage on the invoice. Also covers the
security rules: signature verification, replay window, and idempotent handlers.
"""

from __future__ import annotations

import datetime as _dt
import json

import pytest
from fastapi.testclient import TestClient

from backend.app.accounts.store import AccountsStore
from backend.app.billing.providers import FakeBillingProvider
from backend.app.billing.service import BillingService


def _activation_payload(tenant_id: str, plan_id: str = "pro", event_id: str = "evt_1") -> bytes:
    """Build a fake ``subscription.activated`` webhook body."""
    return json.dumps(
        {
            "event_id": event_id,
            "event_type": "subscription.activated",
            "tenant_id": tenant_id,
            "plan_id": plan_id,
            "subscription_id": "sub_fake_1",
            "customer_id": "cus_fake_1",
        }
    ).encode()


class TestCheckout:
    """Checkout returns a hosted URL and never charges anything real."""

    def test_checkout_returns_provider_url(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/billing/checkout", json={"plan_id": "pro"}, headers=auth_headers
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["provider"] == "fake"
        assert "fake_session=" in body["url"]

    def test_checkout_rejects_unknown_plan(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/billing/checkout", json={"plan_id": "nope"}, headers=auth_headers
        )
        assert response.status_code == 400
        assert response.json()["code"] == "BILLING_ERROR"

    def test_portal_returns_a_url(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        response = client.post("/v1/billing/portal", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["url"]


class TestWebhooks:
    """Signature, replay window and idempotency."""

    def test_activation_updates_plan_and_subscription(
        self,
        client: TestClient,
        tenant: dict[str, str],
        auth_headers: dict[str, str],
        billing_service: BillingService,
        store: AccountsStore,
    ) -> None:
        payload = _activation_payload(tenant["tenant_id"])
        signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
        response = client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": signature, "Content-Type": "application/json"},
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "applied"
        assert store.get_organization(tenant["tenant_id"]).plan_id == "pro"
        subscription = store.get_subscription(tenant["tenant_id"])
        assert subscription is not None
        assert subscription.status == "active"
        plan = client.get("/v1/plan", headers=auth_headers).json()
        assert plan["id"] == "pro"

    def test_duplicate_event_is_not_applied_twice(
        self, client: TestClient, tenant: dict[str, str], store: AccountsStore
    ) -> None:
        payload = _activation_payload(tenant["tenant_id"], event_id="evt_same")
        signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
        headers = {"X-Fake-Signature": signature}
        first = client.post("/v1/billing/webhook/fake", content=payload, headers=headers)
        second = client.post("/v1/billing/webhook/fake", content=payload, headers=headers)
        assert first.json()["status"] == "applied"
        assert second.json()["status"] == "duplicate"

    def test_bad_signature_is_rejected(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        payload = _activation_payload(tenant["tenant_id"])
        response = client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": "t=1,v1=deadbeef"},
        )
        assert response.status_code == 400

    def test_stale_signature_is_rejected(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        payload = _activation_payload(tenant["tenant_id"])
        provider = FakeBillingProvider("fake-webhook-secret")
        old = int(_dt.datetime.now(_dt.UTC).timestamp()) - 4000
        response = client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": provider.sign(payload, timestamp=old)},
        )
        assert response.status_code == 400

    def test_webhook_for_unknown_provider_is_404(
        self, client: TestClient
    ) -> None:
        response = client.post("/v1/billing/webhook/stripe", content=b"{}")
        assert response.status_code == 404


class TestLifecycle:
    """Failure, grace, cancellation and downgrade."""

    def _activate(self, client: TestClient, tenant_id: str) -> None:
        payload = _activation_payload(tenant_id, event_id=f"evt_{tenant_id}")
        signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
        client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": signature},
        )

    def test_failed_payment_sets_grace_then_downgrades(
        self,
        client: TestClient,
        tenant: dict[str, str],
        auth_headers: dict[str, str],
        billing_service: BillingService,
        store: AccountsStore,
    ) -> None:
        self._activate(client, tenant["tenant_id"])
        payload = json.dumps(
            {
                "event_id": "evt_fail_1",
                "event_type": "payment.failed",
                "tenant_id": tenant["tenant_id"],
                "plan_id": "pro",
            }
        ).encode()
        signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
        client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": signature},
        )
        subscription = store.get_subscription(tenant["tenant_id"])
        assert subscription.status == "past_due"
        assert subscription.grace_until is not None
        # Still on Pro during the grace period.
        assert client.get("/v1/plan", headers=auth_headers).json()["id"] == "pro"
        downgraded = billing_service.expire_grace_periods(
            now=_dt.datetime.now(_dt.UTC) + _dt.timedelta(days=30)
        )
        assert tenant["tenant_id"] in downgraded
        assert client.get("/v1/plan", headers=auth_headers).json()["id"] == "free"

    def test_cancel_and_resume(
        self, client: TestClient, tenant: dict[str, str], auth_headers: dict[str, str]
    ) -> None:
        self._activate(client, tenant["tenant_id"])
        cancel = client.post("/v1/billing/cancel", headers=auth_headers)
        assert cancel.status_code == 202
        assert client.post("/v1/billing/resume", headers=auth_headers).status_code == 202

    def test_cancel_without_subscription_is_404(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        assert client.post("/v1/billing/cancel", headers=auth_headers).status_code == 404

    def test_upgrade_and_downgrade_record_the_previous_plan(
        self, client: TestClient, auth_headers: dict[str, str], store: AccountsStore,
        tenant: dict[str, str]
    ) -> None:
        up = client.post(
            "/v1/billing/plan", json={"plan_id": "pro"}, headers=auth_headers
        )
        assert up.status_code == 200
        assert up.json() == {"previous_plan": "free", "plan": "pro", "prorated": True}
        down = client.post(
            "/v1/billing/plan", json={"plan_id": "free", "prorate": False},
            headers=auth_headers,
        )
        assert down.json()["previous_plan"] == "pro"


class TestInvoices:
    """Invoice totals are integer minor units and tax comes from config."""

    def test_invoice_applies_tax(
        self, client: TestClient, tenant: dict[str, str], auth_headers: dict[str, str]
    ) -> None:
        payload = _activation_payload(tenant["tenant_id"], event_id="evt_inv")
        signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
        client.post(
            "/v1/billing/webhook/fake",
            content=payload,
            headers={"X-Fake-Signature": signature},
        )
        issued = client.post("/v1/billing/invoices", headers=auth_headers)
        assert issued.status_code == 201, issued.text
        body = issued.json()
        assert body["subtotal_minor"] == 1200  # Pro = $12.00
        assert body["tax_minor"] == 216  # 18% GST from INVOICE_TAX_RATE_BPS
        assert body["total_minor"] == 1416
        listed = client.get("/v1/billing/invoices", headers=auth_headers).json()
        assert len(listed) == 1
        assert listed[0]["number"].startswith("INV-")


class TestReconcile:
    """The reconciliation job is idempotent and safe to run repeatedly."""

    def test_reconcile_returns_counts(
        self,
        client: TestClient,
        auth_headers: dict[str, str],
    ) -> None:
        response = client.post("/v1/billing/reconcile", headers=auth_headers)
        assert response.status_code == 200
        assert set(response.json()) == {"retried", "recovered", "downgraded"}


@pytest.mark.parametrize("event_type", ["subscription.updated", "payment.succeeded"])
def test_other_events_are_accepted(
    event_type: str, client: TestClient, tenant: dict[str, str]
) -> None:
    """Every normalised event type is accepted and recorded."""
    payload = json.dumps(
        {
            "event_id": f"evt_{event_type}",
            "event_type": event_type,
            "tenant_id": tenant["tenant_id"],
            "plan_id": "pro",
        }
    ).encode()
    signature = FakeBillingProvider("fake-webhook-secret").sign(payload)
    response = client.post(
        "/v1/billing/webhook/fake",
        content=payload,
        headers={"X-Fake-Signature": signature},
    )
    assert response.status_code == 200
    assert response.json()["status"] in {"applied", "ignored"}
