"""Tests for the real billing adapters' signature verification and normalisation.

No network is used: Stripe and Razorpay webhook verification is pure HMAC over the raw
body, so the *security-critical* part of both integrations is fully testable offline. The
outbound HTTP calls are exercised with injected transport doubles.

The Stripe/Razorpay *sandbox* end-to-end run (creating a real subscription) needs live test
keys and is listed in `HANDOFF.md`.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any

import pytest

from backend.app.billing.providers import (
    BillingError,
    FakeBillingProvider,
    RazorpayProvider,
    StripeProvider,
)

STRIPE_SECRET = "sk_test_dummy"  # noqa: S105
STRIPE_WEBHOOK_SECRET = "whsec_test_dummy"  # noqa: S105
RZP_KEY_SECRET = "rzp_secret_dummy"  # noqa: S105
RAZORPAY_WEBHOOK_SECRET = "rzp_whsec_dummy"  # noqa: S105
WRONG_SECRET = "whsec_wrong_value"  # noqa: S105 - deliberately wrong


def stripe_signature(payload: bytes, timestamp: int, secret: str = STRIPE_WEBHOOK_SECRET) -> str:
    """Build a valid ``Stripe-Signature`` header for ``payload``."""
    signed = f"{timestamp}.{payload.decode('utf-8')}"
    digest = hmac.new(secret.encode(), signed.encode(), hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def stripe_event(event_type: str = "checkout.session.completed", **overrides: Any) -> bytes:
    """Build a minimal Stripe event body."""
    body: dict[str, Any] = {
        "id": overrides.pop("id", "evt_123"),
        "type": event_type,
        "data": {
            "object": {
                "metadata": {"tenant_id": "tn_a", "plan_id": "pro"},
                "customer": "cus_a",
                "subscription": "sub_a",
                "current_period_end": 1_800_000_000,
            }
        },
    }
    body.update(overrides)
    return json.dumps(body).encode()


@pytest.fixture()
def stripe() -> StripeProvider:
    """A Stripe provider with a fixed price map and no live client."""
    return StripeProvider(
        secret_key=STRIPE_SECRET,
        webhook_secret=STRIPE_WEBHOOK_SECRET,
        price_ids={"pro": "price_pro"},
    )


class TestStripeWebhooks:
    """Signature verification is the security boundary; test it hard."""

    def test_a_valid_signature_is_accepted_and_normalised(self, stripe: StripeProvider) -> None:
        payload = stripe_event()
        event = stripe.verify_webhook(
            payload, {"stripe-signature": stripe_signature(payload, int(time.time()))}
        )
        assert event.event_type == "subscription.activated"
        assert event.tenant_id == "tn_a"
        assert event.plan_id == "pro"
        assert event.provider_subscription_id == "sub_a"
        assert event.period_end == 1_800_000_000

    def test_the_header_lookup_is_case_insensitive(self, stripe: StripeProvider) -> None:
        payload = stripe_event()
        header = stripe_signature(payload, int(time.time()))
        assert stripe.verify_webhook(payload, {"Stripe-Signature": header}).tenant_id == "tn_a"

    def test_a_missing_header_is_rejected(self, stripe: StripeProvider) -> None:
        with pytest.raises(BillingError) as caught:
            stripe.verify_webhook(stripe_event(), {})
        assert caught.value.status == 400
        assert "missing" in str(caught.value)

    def test_a_tampered_body_is_rejected(self, stripe: StripeProvider) -> None:
        payload = stripe_event()
        header = stripe_signature(payload, int(time.time()))
        tampered = json.dumps({"id": "evt_evil", "type": "invoice.paid"}).encode()
        with pytest.raises(BillingError) as caught:
            stripe.verify_webhook(tampered, {"stripe-signature": header})
        assert "mismatch" in str(caught.value)

    def test_a_wrong_secret_is_rejected(self, stripe: StripeProvider) -> None:
        payload = stripe_event()
        header = stripe_signature(payload, int(time.time()), secret=WRONG_SECRET)
        with pytest.raises(BillingError):
            stripe.verify_webhook(payload, {"stripe-signature": header})

    def test_a_replayed_old_signature_is_rejected(self, stripe: StripeProvider) -> None:
        payload = stripe_event()
        old = int(time.time()) - 3600
        with pytest.raises(BillingError) as caught:
            stripe.verify_webhook(payload, {"stripe-signature": stripe_signature(payload, old)})
        assert "too old" in str(caught.value)

    @pytest.mark.parametrize(
        ("event_type", "expected"),
        [
            ("customer.subscription.created", "subscription.activated"),
            ("customer.subscription.updated", "subscription.updated"),
            ("customer.subscription.deleted", "subscription.canceled"),
            ("invoice.payment_failed", "payment.failed"),
            ("invoice.paid", "payment.succeeded"),
            ("customer.created", "ignored"),
        ],
    )
    def test_event_types_are_mapped_or_ignored(
        self, stripe: StripeProvider, event_type: str, expected: str
    ) -> None:
        payload = stripe_event(event_type)
        event = stripe.verify_webhook(
            payload, {"stripe-signature": stripe_signature(payload, int(time.time()))}
        )
        assert event.event_type == expected

    def test_metadata_tenant_wins_over_client_reference(self) -> None:
        event = StripeProvider._normalise(
            {
                "id": "evt_1",
                "type": "invoice.paid",
                "data": {
                    "object": {
                        "metadata": {"tenant_id": "tn_meta"},
                        "client_reference_id": "tn_ref",
                    }
                },
            }
        )
        assert event.tenant_id == "tn_meta"

    def test_client_reference_is_the_fallback(self) -> None:
        event = StripeProvider._normalise(
            {
                "id": "evt_1",
                "type": "invoice.paid",
                "data": {"object": {"client_reference_id": "tn_ref"}},
            }
        )
        assert event.tenant_id == "tn_ref"


class _FakeHTTP:
    """A tiny httpx double returning a canned JSON body."""

    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self.payload = payload
        self.status = status
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post(self, url: str, data: dict[str, str], headers: dict[str, str] | None = None) -> Any:
        self.calls.append((url, data))
        return _FakeResponse(self.payload, self.status)


class _FakeResponse:
    def __init__(self, payload: dict[str, Any], status: int) -> None:
        self._payload = payload
        self.status_code = status
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"http {self.status_code}")


class TestStripeRequests:
    """Outbound calls: payload shape and error mapping."""

    def test_checkout_session_posts_the_expected_form(self) -> None:
        http = _FakeHTTP({"id": "cs_1", "url": "https://checkout.test/cs_1"})
        provider = StripeProvider(
            secret_key=STRIPE_SECRET,
            webhook_secret=STRIPE_WEBHOOK_SECRET,
            price_ids={"pro": "price_pro"},
            http_client=http,
        )
        session = provider.create_checkout_session(
            tenant_id="tn_a",
            plan_id="pro",
            success_url="https://app.test/ok",
            cancel_url="https://app.test/no",
            customer_email="a@b.co",
        )
        assert session.url == "https://checkout.test/cs_1"
        url, data = http.calls[0]
        assert url.endswith("/checkout/sessions")
        assert data["line_items[0][price]"] == "price_pro"
        assert data["metadata[tenant_id]"] == "tn_a"

    def test_an_unknown_plan_is_a_programming_error(self) -> None:
        provider = StripeProvider(
            secret_key=STRIPE_SECRET,
            webhook_secret=STRIPE_WEBHOOK_SECRET,
            price_ids={"pro": "price_pro"},
            http_client=_FakeHTTP({}),
        )
        with pytest.raises(BillingError):
            provider.create_checkout_session(
                tenant_id="tn_a", plan_id="nope", success_url="s", cancel_url="c",
                customer_email="a@b.co",
            )

    def test_a_5xx_from_stripe_becomes_a_billing_error(self) -> None:
        provider = StripeProvider(
            secret_key=STRIPE_SECRET,
            webhook_secret=STRIPE_WEBHOOK_SECRET,
            price_ids={"pro": "price_pro"},
            http_client=_FakeHTTP({"error": "boom"}, status=500),
        )
        with pytest.raises(BillingError):
            provider.create_checkout_session(
                tenant_id="tn_a", plan_id="pro", success_url="s", cancel_url="c",
                customer_email="a@b.co",
            )


class TestRazorpayWebhooks:
    """Razorpay signs the raw body with the key secret (no timestamp)."""

    def _provider(self) -> RazorpayProvider:
        return RazorpayProvider(
            key_id="rzp_test_dummy",
            key_secret=RZP_KEY_SECRET,
            webhook_secret=RAZORPAY_WEBHOOK_SECRET,
            plan_ids={"pro": "plan_pro"},
        )

    def _headers(self, payload: bytes) -> dict[str, str]:
        digest = hmac.new(
            RAZORPAY_WEBHOOK_SECRET.encode(), payload, hashlib.sha256
        ).hexdigest()
        return {"x-razorpay-signature": digest}

    def test_a_valid_signature_is_accepted(self) -> None:
        payload = json.dumps(
            {
                "event": "subscription.activated",
                "payload": {
                    "subscription": {
                        "entity": {
                            "id": "sub_1",
                            "notes": {"tenant_id": "tn_a", "plan_id": "pro"},
                        }
                    }
                },
            }
        ).encode()
        event = self._provider().verify_webhook(payload, self._headers(payload))
        assert event.tenant_id == "tn_a"
        assert event.plan_id == "pro"

    def test_a_bad_signature_is_rejected(self) -> None:
        payload = b'{"event":"subscription.activated"}'
        with pytest.raises(BillingError) as caught:
            self._provider().verify_webhook(payload, {"x-razorpay-signature": "deadbeef"})
        assert caught.value.status == 400

    def test_a_missing_signature_is_rejected(self) -> None:
        with pytest.raises(BillingError):
            self._provider().verify_webhook(b"{}", {})


class TestFakeProvider:
    """The fake provider is the documented test strategy for Phase 4."""

    def test_it_signs_and_verifies(self) -> None:
        provider = FakeBillingProvider("secret")
        payload = json.dumps(
            {"event_id": "evt_1", "event_type": "payment.succeeded", "tenant_id": "tn_a"}
        ).encode()
        header = provider.sign(payload)
        event = provider.verify_webhook(payload, {"x-fake-signature": header})
        assert event.event_id == "evt_1"

    def test_it_rejects_a_tampered_payload(self) -> None:
        provider = FakeBillingProvider("secret")
        header = provider.sign(b'{"event_id":"evt_1"}')
        with pytest.raises(BillingError):
            provider.verify_webhook(b'{"event_id":"evt_2"}', {"x-fake-signature": header})
