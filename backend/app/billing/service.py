"""Billing state machine: provider events -> subscription + plan (ADR-0003).

Every transition is idempotent on the provider event id and every write to
``subscriptions``/``organizations`` happens in one transaction together with the
``billing_events`` row, so a retried webhook can never apply twice and a crash
cannot leave the plan out of sync with the subscription.

Failure policy: a handler exception records the event as failed and pushes it to
``billing_dead_letters``; the HTTP layer still returns 200 so the provider does not
retry forever. :meth:`BillingService.reconcile` re-drives dead letters, which is
also the reconciliation job comparing provider state with local state.
"""

from __future__ import annotations

import datetime as _dt
import logging
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

from db.saas_models import (
    BillingEvent,
    Invoice,
    Organization,
    Plan,
    Subscription,
)
from sqlalchemy import select

from backend.app.accounts.store import AccountsStore, get_accounts_store
from backend.app.billing.providers import (
    BillingError,
    BillingProvider,
    ProviderEvent,
    build_billing_provider,
)

__all__ = ["BillingService", "CheckoutContext", "get_billing_service"]

_log = logging.getLogger(__name__)

DOWNGRADE_PLAN = "free"


@dataclass(frozen=True)
class CheckoutContext:
    """Everything the caller needs to start a checkout.

    Attributes:
        url: Hosted checkout URL.
        session_id: Provider session id.
        provider: Provider name.
        plan_id: Target plan.
    """

    url: str
    session_id: str
    provider: str
    plan_id: str


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _as_utc(value: _dt.datetime | None) -> _dt.datetime | None:
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=_dt.UTC)


class BillingService:
    """Coordinates checkout, webhook handling, cancellation and invoicing.

    Args:
        store: Accounts/subscription persistence.
        provider: Payment provider implementation.
        grace_days: Days of service after a failed payment before downgrade.
        tax_rate_bps: Tax rate applied to generated invoices (basis points).
        clock: Injectable clock for tests.
    """

    def __init__(
        self,
        store: AccountsStore,
        provider: BillingProvider,
        *,
        grace_days: int = 7,
        tax_rate_bps: int = 0,
        clock: Any | None = None,
    ) -> None:
        self._store = store
        self._provider = provider
        self._grace_days = grace_days
        self._tax_rate_bps = tax_rate_bps
        self._clock = clock or _now

    @classmethod
    def from_settings(cls, store: AccountsStore | None = None) -> BillingService:
        """Build the service from settings.

        Args:
            store: Optional store override.

        Returns:
            A configured :class:`BillingService`.
        """
        from backend.app.settings import get_settings

        settings = get_settings()
        return cls(
            store or get_accounts_store(),
            build_billing_provider(settings),
            grace_days=settings.billing_grace_days,
            tax_rate_bps=settings.invoice_tax_rate_bps,
        )

    @property
    def provider(self) -> BillingProvider:
        """Return the configured provider."""
        return self._provider

    # -------------------------------------------------------------- checkout
    def start_checkout(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        customer_email: str,
        success_url: str,
        cancel_url: str,
    ) -> CheckoutContext:
        """Create a hosted checkout session for a plan upgrade.

        Args:
            tenant_id: The tenant buying.
            plan_id: Target plan.
            customer_email: Billing email.
            success_url: Redirect after success.
            cancel_url: Redirect after cancellation.

        Returns:
            A :class:`CheckoutContext`.

        Raises:
            BillingError: When the plan is unknown or the provider fails.
        """
        plan = self._store.get_plan(plan_id)
        if plan is None:
            raise BillingError(
                f"unknown plan {plan_id!r}", provider=self._provider.name, status=400
            )
        session = self._provider.create_checkout_session(
            tenant_id=tenant_id,
            plan_id=plan_id,
            customer_email=customer_email,
            success_url=success_url,
            cancel_url=cancel_url,
        )
        self._store.audit(
            action="billing_checkout_started",
            tenant_id=tenant_id,
            target=plan_id,
            detail={"provider": self._provider.name, "session_id": session.session_id},
        )
        return CheckoutContext(
            url=session.url,
            session_id=session.session_id,
            provider=session.provider,
            plan_id=plan_id,
        )

    def portal_url(self, tenant_id: str, return_url: str) -> str:
        """Return a hosted customer-portal URL (or the in-app page)."""
        return self._provider.create_portal_session(tenant_id=tenant_id, return_url=return_url)

    # --------------------------------------------------------------- webhooks
    def handle_webhook(
        self, payload: bytes, headers: dict[str, str]
    ) -> dict[str, Any]:
        """Verify, deduplicate and apply one provider webhook.

        Args:
            payload: Raw request body.
            headers: Request headers.

        Returns:
            ``{"status": "applied" | "duplicate" | "ignored" | "failed",
            "event_id": ..., "event_type": ...}``.
        """
        event = self._provider.verify_webhook(payload, headers)
        self._observe("received")
        if not event.event_id:
            # No idempotency key means we cannot safely apply it.
            raise BillingError("webhook has no event id", provider=self._provider.name, status=400)
        if self._event_seen(event.event_id):
            self._observe("duplicate")
            return {
                "status": "duplicate",
                "event_id": event.event_id,
                "event_type": event.event_type,
            }
        try:
            with self._store.transaction() as session:
                session.add(
                    BillingEvent(
                        event_id=event.event_id,
                        provider=self._provider.name,
                        event_type=event.event_type,
                        tenant_id=event.tenant_id,
                        payload=event.raw,
                    )
                )
                session.flush()
                outcome = self._apply(event, session)
                record = session.get(BillingEvent, event.event_id)
                if record is not None:
                    record.processed_at = _now()
                    record.outcome = outcome
            self._observe(outcome)
            return {
                "status": outcome if outcome != "ignored" else "ignored",
                "event_id": event.event_id,
                "event_type": event.event_type,
            }
        except Exception as exc:  # noqa: BLE001 - dead-letter, never 500 to provider
            self._dead_letter(event, exc)
            self._observe("failed")
            return {
                "status": "failed",
                "event_id": event.event_id,
                "event_type": event.event_type,
            }

    @staticmethod
    def _observe(outcome: str) -> None:
        """Count a webhook outcome (bounded label values only)."""
        from backend.app.productization.metrics import get_metrics

        get_metrics().increment("rag_billing_webhook_total", outcome=outcome)

    def _event_seen(self, event_id: str) -> bool:
        """Return True when this provider event was already processed."""
        return self._store_event(event_id) is not None

    def _store_event(self, event_id: str) -> BillingEvent | None:
        """Fetch a billing event row (session-scoped helper)."""
        with self._store.transaction() as session:
            return session.get(BillingEvent, event_id)

    def _dead_letter(self, event: ProviderEvent, exc: Exception) -> None:
        """Record a failed event for the reconciliation job."""
        from db.saas_models import BillingDeadLetter

        _log.error(
            "billing event failed: id=%s type=%s error=%s",
            event.event_id,
            event.event_type,
            type(exc).__name__,
        )
        try:
            with self._store.transaction() as session:
                session.add(
                    BillingDeadLetter(
                        dead_letter_id=f"dl_{uuid.uuid4().hex[:16]}",
                        provider=self._provider.name,
                        event_id=event.event_id,
                        event_type=event.event_type,
                        payload=event.raw,
                        error=str(exc)[:500],
                    )
                )
        except Exception:  # noqa: BLE001 - last resort
            _log.exception("could not persist billing dead letter")

    def _apply(self, event: ProviderEvent, session: Any) -> str:
        """Apply one normalised event inside the caller's transaction.

        Args:
            event: The verified event.
            session: The open SQLAlchemy session.

        Returns:
            The outcome label stored on the billing event row.
        """
        if event.event_type == "ignored" or not event.tenant_id:
            return "ignored"
        organization = session.get(Organization, event.tenant_id)
        if organization is None:
            return "ignored"
        now = self._clock()
        existing = session.scalar(
            select(Subscription).where(Subscription.tenant_id == event.tenant_id)
        )
        period_end = (
            _dt.datetime.fromtimestamp(event.period_end, _dt.UTC)
            if event.period_end
            else now + _dt.timedelta(days=30)
        )
        if event.event_type in {"subscription.activated", "subscription.updated"}:
            plan_id = event.plan_id or (
                existing.plan_id if existing is not None else organization.plan_id
            )
            self._store.upsert_subscription(
                session,
                subscription_id=(
                    existing.subscription_id
                    if existing is not None
                    else f"sub_{uuid.uuid4().hex[:16]}"
                ),
                tenant_id=event.tenant_id,
                plan_id=plan_id,
                provider=self._provider.name,
                provider_customer_id=event.provider_customer_id,
                provider_subscription_id=event.provider_subscription_id,
                status="active",
                current_period_start=now,
                current_period_end=period_end,
                cancel_at_period_end=False,
                grace_until=None,
            )
            organization.plan_id = plan_id
            organization.updated_at = now
            return "applied"
        if event.event_type == "payment.succeeded":
            if existing is not None:
                existing.status = "active"
                existing.grace_until = None
                existing.current_period_end = period_end
            organization.plan_id = event.plan_id or organization.plan_id
            return "applied"
        if event.event_type == "payment.failed":
            grace_until = now + _dt.timedelta(days=self._grace_days)
            if existing is not None:
                existing.status = "past_due"
                existing.grace_until = grace_until
                self._store.upsert_subscription(
                    session,
                    subscription_id=existing.subscription_id,
                    tenant_id=event.tenant_id,
                    plan_id=existing.plan_id,
                    provider=existing.provider,
                    provider_customer_id=existing.provider_customer_id,
                    provider_subscription_id=existing.provider_subscription_id,
                    status="past_due",
                    current_period_start=existing.current_period_start,
                    current_period_end=existing.current_period_end,
                    cancel_at_period_end=existing.cancel_at_period_end,
                    grace_until=grace_until,
                )
            self._store.audit(
                action="billing_payment_failed",
                tenant_id=event.tenant_id,
                detail={"grace_until": grace_until.isoformat()},
            )
            return "applied"
        if event.event_type == "subscription.canceled":
            if existing is not None:
                self._store.upsert_subscription(
                    session,
                    subscription_id=existing.subscription_id,
                    tenant_id=event.tenant_id,
                    plan_id=existing.plan_id,
                    provider=existing.provider,
                    provider_customer_id=existing.provider_customer_id,
                    provider_subscription_id=existing.provider_subscription_id,
                    status="canceled",
                    current_period_start=existing.current_period_start,
                    current_period_end=existing.current_period_end,
                    cancel_at_period_end=True,
                    grace_until=None,
                )
            self._store.audit(
                action="billing_canceled", tenant_id=event.tenant_id, target=event.event_id
            )
            return "applied"
        return "ignored"

    # ------------------------------------------------------------- lifecycle
    def cancel_at_period_end(self, tenant_id: str) -> bool:
        """Mark the subscription to end at the current period end.

        Args:
            tenant_id: The tenant.

        Returns:
            True when a subscription was updated.
        """
        with self._store.transaction() as session:
            subscription = session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant_id)
            )
            if subscription is None:
                return False
            subscription.cancel_at_period_end = True
            subscription.updated_at = _now()
        self._store.audit(action="billing_cancel_requested", tenant_id=tenant_id)
        return True

    def resume(self, tenant_id: str) -> bool:
        """Undo a pending cancellation."""
        with self._store.transaction() as session:
            subscription = session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant_id)
            )
            if subscription is None:
                return False
            subscription.cancel_at_period_end = False
            subscription.updated_at = _now()
        return True

    def apply_plan_change(
        self,
        *,
        tenant_id: str,
        plan_id: str,
        prorate: bool = True,
    ) -> dict[str, Any]:
        """Change the plan immediately (upgrade/downgrade) and record it.

        Args:
            tenant_id: The tenant.
            plan_id: Target plan.
            prorate: Whether the change is prorated. Proration itself is applied by
                the provider when it owns the subscription; this method records the
                intent and the granted plan so local state is never stale.

        Returns:
            ``{"previous_plan": ..., "plan": ..., "prorated": bool}``.

        Raises:
            BillingError: When the plan does not exist.
        """
        plan = self._store.get_plan(plan_id)
        if plan is None:
            raise BillingError(
                f"unknown plan {plan_id!r}", provider=self._provider.name, status=400
            )
        organization = self._store.get_organization(tenant_id)
        previous = organization.plan_id if organization is not None else None
        with self._store.transaction() as session:
            self._store.update_organization_plan(tenant_id, plan_id, session=session)
            subscription = session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant_id)
            )
            if subscription is not None:
                subscription.plan_id = plan_id
                subscription.updated_at = _now()
        self._store.audit(
            action="billing_plan_changed",
            tenant_id=tenant_id,
            target=plan_id,
            detail={"previous": previous, "prorated": prorate},
        )
        return {"previous_plan": previous, "plan": plan_id, "prorated": prorate}

    def expire_grace_periods(self, now: _dt.datetime | None = None) -> list[str]:
        """Downgrade tenants whose grace period has elapsed.

        Args:
            now: Override for tests.

        Returns:
            Tenant ids that were downgraded.
        """
        moment = now or self._clock()
        downgraded: list[str] = []
        with self._store.transaction() as session:
            subscriptions = list(
                session.scalars(select(Subscription).where(Subscription.status == "past_due"))
            )
            for subscription in subscriptions:
                grace_until = _as_utc(subscription.grace_until)
                if grace_until is None or grace_until > moment:
                    continue
                subscription.status = "canceled"
                organization = session.get(Organization, subscription.tenant_id)
                if organization is not None:
                    organization.plan_id = DOWNGRADE_PLAN
                downgraded.append(subscription.tenant_id)
        for tenant_id in downgraded:
            self._store.audit(
                action="billing_downgraded_after_grace",
                tenant_id=tenant_id,
                detail={"plan": DOWNGRADE_PLAN},
            )
        return downgraded

    # -------------------------------------------------------------- invoices
    def issue_invoice(self, tenant_id: str) -> Invoice:
        """Generate a draft invoice for the tenant's current period usage.

        Tax is applied from ``INVOICE_TAX_RATE_BPS``; the accountant owns the rate
        and the registration (GST/VAT). Amounts are integer minor units.

        Args:
            tenant_id: The tenant to invoice.

        Returns:
            The persisted invoice row.

        Raises:
            BillingError: When the tenant has no plan or subscription.
        """
        organization = self._store.get_organization(tenant_id)
        renewal = self._store.get_subscription(tenant_id)
        if organization is None:
            raise BillingError("unknown tenant", provider=self._provider.name, status=404)
        plan: Plan | None = self._store.get_plan(organization.plan_id)
        if plan is None:
            raise BillingError("tenant has no plan", provider=self._provider.name, status=400)
        now = self._clock()
        period_start = (
            _as_utc(renewal.current_period_start) if renewal is not None else None
        ) or now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        period_end = (
            _as_utc(renewal.current_period_end) if renewal is not None else None
        ) or (period_start + _dt.timedelta(days=30))
        line_items: list[dict[str, Any]] = [
            {
                "description": f"{plan.display_name} plan ({plan.billing_interval})",
                "quantity": 1,
                "unit_amount_minor": int(plan.price_minor),
                "amount_minor": int(plan.price_minor),
            }
        ]
        subtotal = int(plan.price_minor)
        usage = self._store.usage_totals(tenant_id, period_start, period_end)
        overage_units = 0
        if plan.included_routing_calls is not None and plan.overage_routing_call_micro_usd:
            routed = usage.quantity("routing_call")
            overage_units = max(0, routed - int(plan.included_routing_calls))
            if overage_units:
                overage_micro = overage_units * int(plan.overage_routing_call_micro_usd)
                overage_minor = overage_micro // 10_000  # micro-USD -> cents
                line_items.append(
                    {
                        "description": "Routing call overage",
                        "quantity": overage_units,
                        "unit_amount_minor": int(plan.overage_routing_call_micro_usd) // 10_000,
                        "amount_minor": overage_minor,
                    }
                )
                subtotal += overage_minor
        tax = (subtotal * self._tax_rate_bps) // 10_000
        invoice = Invoice(
            invoice_id=f"inv_{uuid.uuid4().hex[:16]}",
            tenant_id=tenant_id,
            provider=self._provider.name,
            number=f"INV-{now:%Y%m}-{secrets.token_hex(3).upper()}",
            period_start=period_start,
            period_end=period_end,
            subtotal_minor=subtotal,
            tax_minor=tax,
            total_minor=subtotal + tax,
            currency=plan.currency,
            status="open",
            line_items=line_items,
            issued_at=now,
        )
        with self._store.transaction() as session:
            session.add(invoice)
            session.flush()
        return invoice

    def list_invoices(self, tenant_id: str, limit: int = 50) -> list[Invoice]:
        """Return the tenant's invoices, newest first.

        Args:
            tenant_id: The tenant.
            limit: Maximum rows.

        Returns:
            Invoice rows.
        """
        with self._store.transaction() as session:
            return list(
                session.scalars(
                    select(Invoice)
                    .where(Invoice.tenant_id == tenant_id)
                    .order_by(Invoice.period_start.desc())
                    .limit(limit)
                )
            )

    # -------------------------------------------------------- reconciliation
    def reconcile(self, limit: int = 50) -> dict[str, int]:
        """Re-drive dead-lettered events and expire finished grace periods.

        Args:
            limit: Maximum dead letters to re-drive.

        Returns:
            ``{"retried": n, "recovered": n, "downgraded": n}``.
        """
        from db.saas_models import BillingDeadLetter

        recovered = 0
        retried = 0
        with self._store.transaction() as session:
            letters = list(
                session.scalars(
                    select(BillingDeadLetter)
                    .where(BillingDeadLetter.resolved_at.is_(None))
                    .limit(limit)
                )
            )
        for letter in letters:
            retried += 1
            try:
                with self._store.transaction() as session:
                    payload = dict(letter.payload or {})
                    event = self._provider_event_from_row(letter, payload)
                    self._apply(event, session)
                    row = session.get(BillingDeadLetter, letter.dead_letter_id)
                    if row is not None:
                        row.resolved_at = _now()
                recovered += 1
            except Exception:  # noqa: BLE001 - stays dead for the next run
                _log.warning("dead letter %s still failing", letter.dead_letter_id, exc_info=True)
        downgraded = self.expire_grace_periods()
        return {"retried": retried, "recovered": recovered, "downgraded": len(downgraded)}

    @staticmethod
    def _provider_event_from_row(letter: Any, payload: dict[str, Any]) -> ProviderEvent:
        """Rebuild a normalised event from a stored dead letter."""
        metadata = (payload.get("data") or {}).get("object") or {}
        return ProviderEvent(
            event_id=str(letter.event_id or ""),
            event_type=str(letter.event_type or "ignored"),
            tenant_id=(metadata.get("metadata") or {}).get("tenant_id")
            or payload.get("tenant_id"),
            plan_id=(metadata.get("metadata") or {}).get("plan_id") or payload.get("plan_id"),
            provider_subscription_id=payload.get("subscription_id"),
            provider_customer_id=payload.get("customer_id"),
            raw=payload,
        )


_service: BillingService | None = None


def get_billing_service() -> BillingService:
    """Return the process-wide billing service."""
    global _service
    if _service is None:
        _service = BillingService.from_settings()
    return _service


def set_billing_service(service: BillingService | None) -> None:
    """Override the process-wide service (tests).

    Args:
        service: The service to install, or None to reset.
    """
    global _service
    _service = service
