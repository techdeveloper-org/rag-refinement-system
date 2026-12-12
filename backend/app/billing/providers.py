"""Payment-provider implementations: Stripe, Razorpay and a deterministic fake.

No vendor SDK is used. Both providers expose plain HTTPS JSON APIs, so ``httpx``
plus an HMAC comparison for webhook signatures is enough -- that avoids two large
dependencies whose release cadence we do not control, and keeps the webhook
verification logic visible in our own code (it is security-critical).

Security rules enforced here (Phase 4.3):
    * signatures are verified with :func:`hmac.compare_digest` (constant time);
    * a timestamp older than :data:`SIGNATURE_TOLERANCE_SECONDS` is rejected
      (replay protection);
    * no provider error body is ever returned to an end user verbatim;
    * live keys are never required: ``BILLING_PROVIDER=fake`` is the default.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

__all__ = [
    "BillingError",
    "BillingProvider",
    "CheckoutSession",
    "FakeBillingProvider",
    "ProviderEvent",
    "RazorpayProvider",
    "StripeProvider",
    "SIGNATURE_TOLERANCE_SECONDS",
    "build_billing_provider",
]

_log = logging.getLogger(__name__)

SIGNATURE_TOLERANCE_SECONDS = 300
"""Maximum age of a signed webhook (replay window)."""


class BillingError(RuntimeError):
    """A billing operation failed.

    Attributes:
        provider: Provider name.
        retryable: True for transient transport/5xx failures.
        status: Upstream status when known.
    """

    def __init__(
        self,
        message: str,
        *,
        provider: str = "unknown",
        retryable: bool = False,
        status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.retryable = retryable
        self.status = status


@dataclass(frozen=True)
class CheckoutSession:
    """A hosted checkout the customer is redirected to.

    Attributes:
        url: Hosted checkout URL.
        session_id: Provider session id.
        provider: Provider name.
    """

    url: str
    session_id: str
    provider: str


@dataclass(frozen=True)
class ProviderEvent:
    """A verified webhook event, normalised across providers.

    Attributes:
        event_id: Provider event id (the idempotency key).
        event_type: Normalised type: ``subscription.activated``,
            ``subscription.updated``, ``subscription.canceled``,
            ``payment.failed``, ``payment.succeeded``, ``ignored``.
        tenant_id: Tenant the event refers to (from metadata/notes).
        plan_id: Plan the event moves the tenant to, when applicable.
        provider_subscription_id: Provider-side subscription id.
        provider_customer_id: Provider-side customer id.
        period_end: Period end when the provider supplies it (epoch seconds).
        raw: The parsed provider payload (stored for audit; never logged whole).
    """

    event_id: str
    event_type: str
    tenant_id: str | None = None
    plan_id: str | None = None
    provider_subscription_id: str | None = None
    provider_customer_id: str | None = None
    period_end: int | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class BillingProvider(Protocol):
    """What the application needs from a payment provider."""

    name: str

    def create_checkout_session(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Create a hosted checkout session."""
        ...

    def create_portal_session(self, *, tenant_id: str, return_url: str) -> str:
        """Create a hosted customer-portal session and return its URL."""
        ...

    def verify_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        """Verify the signature and normalise the event."""
        ...


def _parse_plan_price_map(raw: str) -> dict[str, str]:
    """Parse ``plan_id=price_id,plan_id=price_id`` into a mapping."""
    mapping: dict[str, str] = {}
    for item in raw.split(","):
        if "=" not in item:
            continue
        plan_id, price_id = item.split("=", 1)
        if plan_id.strip() and price_id.strip():
            mapping[plan_id.strip()] = price_id.strip()
    return mapping


class StripeProvider:
    """Stripe Checkout + Customer Portal + webhooks (global cards).

    Args:
        secret_key: Stripe secret key (test key in every non-production use).
        webhook_secret: Endpoint signing secret.
        price_ids: ``plan_id -> price_id`` map.
        base_url: API base (overridable for tests).
        http_client: Optional httpx client (tests inject a transport double).
    """

    name = "stripe"
    _API = "https://api.stripe.com/v1"

    def __init__(
        self,
        *,
        secret_key: str,
        webhook_secret: str,
        price_ids: dict[str, str],
        base_url: str | None = None,
        http_client: Any | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._webhook_secret = webhook_secret
        self._price_ids = price_ids
        self._base_url = base_url or self._API
        self._client = http_client

    def _http(self) -> Any:
        """Return the httpx client, constructing one lazily."""
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=15.0)
        return self._client

    def _post(self, path: str, data: dict[str, str]) -> dict[str, Any]:
        """POST a form-encoded request to Stripe and return the JSON body.

        Args:
            path: API path (``/checkout/sessions``).
            data: Form fields.

        Returns:
            The parsed response.

        Raises:
            BillingError: On a transport error or a non-2xx response.
        """
        try:
            response = self._http().post(
                f"{self._base_url}{path}",
                data=data,
                headers={"Authorization": f"Bearer {self._secret_key}"},
            )
        except Exception as exc:  # noqa: BLE001
            raise BillingError(
                f"stripe transport error: {type(exc).__name__}",
                provider=self.name,
                retryable=True,
            ) from exc
        if response.status_code >= 400:
            raise BillingError(
                "stripe request rejected",
                provider=self.name,
                retryable=response.status_code >= 500,
                status=response.status_code,
            )
        return dict(response.json())

    def create_checkout_session(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Create a Stripe Checkout session in subscription mode."""
        price_id = self._price_ids.get(plan_id)
        if not price_id:
            raise BillingError(
                f"no Stripe price configured for plan {plan_id!r}",
                provider=self.name,
                status=400,
            )
        payload = {
            "mode": "subscription",
            "success_url": success_url,
            "cancel_url": cancel_url,
            "customer_email": customer_email,
            "client_reference_id": tenant_id,
            "line_items[0][price]": price_id,
            "line_items[0][quantity]": "1",
            "metadata[tenant_id]": tenant_id,
            "metadata[plan_id]": plan_id,
            "subscription_data[metadata][tenant_id]": tenant_id,
            "subscription_data[metadata][plan_id]": plan_id,
        }
        body = self._post("/checkout/sessions", payload)
        return CheckoutSession(
            url=str(body.get("url", "")), session_id=str(body.get("id", "")), provider=self.name
        )

    def create_portal_session(self, *, tenant_id: str, return_url: str) -> str:
        """Create a Stripe billing-portal session for a customer."""
        body = self._post(
            "/billing_portal/sessions",
            {"customer": tenant_id, "return_url": return_url},
        )
        return str(body.get("url", ""))

    def verify_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        """Verify ``Stripe-Signature`` and normalise the event.

        Args:
            payload: Raw request body.
            headers: Request headers (case-insensitive lookup).

        Returns:
            A normalised :class:`ProviderEvent`.

        Raises:
            BillingError: When the signature is missing, stale or wrong.
        """
        header = headers.get("stripe-signature") or headers.get("Stripe-Signature") or ""
        parts = dict(
            item.split("=", 1) for item in header.split(",") if "=" in item
        )
        timestamp = parts.get("t")
        signature = parts.get("v1")
        if not timestamp or not signature:
            raise BillingError("missing stripe signature", provider=self.name, status=400)
        if abs(time.time() - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
            raise BillingError("stripe signature timestamp too old", provider=self.name, status=400)
        expected = hmac.new(
            self._webhook_secret.encode(),
            f"{timestamp}.{payload.decode('utf-8', errors='replace')}".encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise BillingError("stripe signature mismatch", provider=self.name, status=400)
        body = json.loads(payload.decode("utf-8"))
        return self._normalise(body)

    @staticmethod
    def _normalise(body: dict[str, Any]) -> ProviderEvent:
        """Map a Stripe event onto the application's normalised event names."""
        event_type = str(body.get("type", ""))
        data = (body.get("data") or {}).get("object") or {}
        metadata = data.get("metadata") or {}
        mapping = {
            "checkout.session.completed": "subscription.activated",
            "customer.subscription.created": "subscription.activated",
            "customer.subscription.updated": "subscription.updated",
            "customer.subscription.deleted": "subscription.canceled",
            "invoice.payment_failed": "payment.failed",
            "invoice.paid": "payment.succeeded",
        }
        period_end = data.get("current_period_end")
        return ProviderEvent(
            event_id=str(body.get("id", "")),
            event_type=mapping.get(event_type, "ignored"),
            tenant_id=metadata.get("tenant_id") or data.get("client_reference_id"),
            plan_id=metadata.get("plan_id"),
            provider_subscription_id=data.get("subscription") or data.get("id"),
            provider_customer_id=data.get("customer"),
            period_end=int(period_end) if isinstance(period_end, (int, float)) else None,
            raw=body,
        )


class RazorpayProvider:
    """Razorpay subscriptions (India: UPI/cards) with webhook verification.

    Args:
        key_id: Razorpay key id.
        key_secret: Razorpay key secret.
        webhook_secret: Webhook signing secret.
        plan_ids: ``plan_id -> razorpay plan_id`` map.
        base_url: API base (overridable for tests).
        http_client: Optional httpx client.
    """

    name = "razorpay"
    _API = "https://api.razorpay.com/v1"

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        webhook_secret: str,
        plan_ids: dict[str, str],
        base_url: str | None = None,
        http_client: Any | None = None,
    ) -> None:
        self._key_id = key_id
        self._key_secret = key_secret
        self._webhook_secret = webhook_secret
        self._plan_ids = plan_ids
        self._base_url = base_url or self._API
        self._client = http_client

    def _http(self) -> Any:
        """Return the httpx client, constructing one lazily."""
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=15.0)
        return self._client

    def create_checkout_session(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Create a Razorpay subscription and return its hosted short URL."""
        razorpay_plan = self._plan_ids.get(plan_id)
        if not razorpay_plan:
            raise BillingError(
                f"no Razorpay plan configured for {plan_id!r}",
                provider=self.name,
                status=400,
            )
        try:
            response = self._http().post(
                f"{self._base_url}/subscriptions",
                auth=(self._key_id, self._key_secret),
                json={
                    "plan_id": razorpay_plan,
                    "total_count": 12,
                    "quantity": 1,
                    "customer_notify": 1,
                    "notes": {"tenant_id": tenant_id, "plan_id": plan_id},
                },
            )
        except Exception as exc:  # noqa: BLE001
            raise BillingError(
                f"razorpay transport error: {type(exc).__name__}",
                provider=self.name,
                retryable=True,
            ) from exc
        if response.status_code >= 400:
            raise BillingError(
                "razorpay request rejected",
                provider=self.name,
                retryable=response.status_code >= 500,
                status=response.status_code,
            )
        body = dict(response.json())
        return CheckoutSession(
            url=str(body.get("short_url", success_url)),
            session_id=str(body.get("id", "")),
            provider=self.name,
        )

    def create_portal_session(self, *, tenant_id: str, return_url: str) -> str:
        """Razorpay has no hosted portal; the in-app billing page is the portal."""
        return return_url

    def verify_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        """Verify ``X-Razorpay-Signature`` and normalise the event."""
        signature = headers.get("x-razorpay-signature") or ""
        expected = hmac.new(self._webhook_secret.encode(), payload, hashlib.sha256).hexdigest()
        if not signature or not hmac.compare_digest(expected, signature):
            raise BillingError("razorpay signature mismatch", provider=self.name, status=400)
        body = json.loads(payload.decode("utf-8"))
        event = str(body.get("event", ""))
        entity = (
            (body.get("payload") or {}).get("subscription", {}).get("entity")
            or (body.get("payload") or {}).get("payment", {}).get("entity")
            or {}
        )
        notes = entity.get("notes") or {}
        mapping = {
            "subscription.activated": "subscription.activated",
            "subscription.charged": "payment.succeeded",
            "subscription.cancelled": "subscription.canceled",
            "subscription.halted": "payment.failed",
            "payment.failed": "payment.failed",
        }
        return ProviderEvent(
            event_id=str(
                body.get("event_id")
                or (body.get("payload") or {})
                .get("payment", {})
                .get("entity", {})
                .get("id", "")
            ),
            event_type=mapping.get(event, "ignored"),
            tenant_id=notes.get("tenant_id"),
            plan_id=notes.get("plan_id"),
            provider_subscription_id=entity.get("id"),
            provider_customer_id=entity.get("customer_id"),
            raw=body,
        )


class FakeBillingProvider:
    """Deterministic provider for tests, local runs and the e2e script.

    It performs no network I/O and signs webhooks with a local secret, so the whole
    state machine (checkout -> webhook -> active -> cancel -> grace -> downgrade)
    is exercised without any payment account and without live keys.

    Args:
        webhook_secret: Secret used to sign/verify fake webhooks.
    """

    name = "fake"

    def __init__(self, webhook_secret: str = "fake-webhook-secret") -> None:  # noqa: S107 - test-only fake provider  # nosec B107
        """Initialize the fake provider.

        Args:
            webhook_secret: Secret used to sign/verify fake webhooks. The default is
                a placeholder for local runs and tests only; it is not a real
                credential and never authenticates against a live service.
        """
        self._webhook_secret = webhook_secret

    def create_checkout_session(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutSession:
        """Return a local checkout URL that carries the session parameters."""
        session_id = f"cs_fake_{tenant_id}_{plan_id}"
        return CheckoutSession(
            url=f"{success_url}?fake_session={session_id}",
            session_id=session_id,
            provider=self.name,
        )

    def create_portal_session(self, *, tenant_id: str, return_url: str) -> str:
        """Return the in-app billing page as the portal."""
        return return_url

    def sign(self, payload: bytes, timestamp: int | None = None) -> str:
        """Produce a webhook signature for a fake payload (test helper)."""
        stamp = timestamp or int(time.time())
        digest = hmac.new(
            self._webhook_secret.encode(),
            f"{stamp}.".encode() + payload,
            hashlib.sha256,
        ).hexdigest()
        return f"t={stamp},v1={digest}"

    def verify_webhook(self, payload: bytes, headers: dict[str, str]) -> ProviderEvent:
        """Verify a fake signature and normalise the event."""
        header = headers.get("x-fake-signature") or ""
        parts = dict(item.split("=", 1) for item in header.split(",") if "=" in item)
        timestamp = parts.get("t")
        signature = parts.get("v1")
        if not timestamp or not signature:
            raise BillingError("missing fake signature", provider=self.name, status=400)
        if abs(time.time() - int(timestamp)) > SIGNATURE_TOLERANCE_SECONDS:
            raise BillingError("fake signature expired", provider=self.name, status=400)
        expected = hmac.new(
            self._webhook_secret.encode(),
            f"{timestamp}.".encode() + payload,
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise BillingError("fake signature mismatch", provider=self.name, status=400)
        body = json.loads(payload.decode("utf-8"))
        return ProviderEvent(
            event_id=str(body.get("event_id", "")),
            event_type=str(body.get("event_type", "ignored")),
            tenant_id=body.get("tenant_id"),
            plan_id=body.get("plan_id"),
            provider_subscription_id=body.get("subscription_id"),
            provider_customer_id=body.get("customer_id"),
            period_end=body.get("period_end"),
            raw=body,
        )


def build_billing_provider(settings: Any | None = None) -> BillingProvider:
    """Build the configured billing provider.

    Args:
        settings: Optional settings override.

    Returns:
        A :class:`BillingProvider`.

    Raises:
        BillingError: When a hosted provider is selected without its secrets.
    """
    if settings is None:
        from backend.app.settings import get_settings

        settings = get_settings()
    choice = str(getattr(settings, "billing_provider", "fake")).strip().lower()
    if choice == "stripe":
        if not settings.stripe_secret_key or not settings.stripe_webhook_secret:
            raise BillingError(
                "BILLING_PROVIDER=stripe requires STRIPE_SECRET_KEY and "
                "STRIPE_WEBHOOK_SECRET",
                provider="stripe",
            )
        return StripeProvider(
            secret_key=settings.stripe_secret_key,
            webhook_secret=settings.stripe_webhook_secret,
            price_ids=_parse_plan_price_map(settings.stripe_price_ids),
        )
    if choice == "razorpay":
        if not settings.razorpay_key_id or not settings.razorpay_key_secret:
            raise BillingError(
                "BILLING_PROVIDER=razorpay requires RAZORPAY_KEY_ID and "
                "RAZORPAY_KEY_SECRET",
                provider="razorpay",
            )
        return RazorpayProvider(
            key_id=settings.razorpay_key_id,
            key_secret=settings.razorpay_key_secret,
            webhook_secret=settings.razorpay_webhook_secret or "",
            plan_ids={},
        )
    if choice == "manual":
        # Operator invoices by hand; webhooks never arrive. The fake provider is
        # used for signature plumbing so the code paths stay identical.
        return FakeBillingProvider()
    return FakeBillingProvider()
