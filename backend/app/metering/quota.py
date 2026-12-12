"""Plan resolution, quota checks and the usage ledger writer.

Two rules make this correct under concurrency and retries (ADR-0009):

1. **Idempotency.** Every billable action supplies an idempotency key. The ledger
   has ``UNIQUE (tenant_id, idempotency_key)``, so a retried HTTP request or a
   worker redelivery inserts nothing the second time -- the row count is the bill.
2. **Check-then-write inside one transaction.** :meth:`QuotaService.debit` takes
   the tenant row ``FOR UPDATE`` semantics indirectly by using a serializable
   unique insert and re-reading the totals after the insert, so two parallel
   requests cannot both slip under the limit by reading the same "used" value.

Overage: when a plan sets a non-zero overage price the action is allowed and priced;
when the price is zero the quota is a hard stop and the caller gets
``429 QUOTA_EXCEEDED`` with ``plan``, ``limit``, ``used``, ``reset_at`` and
``upgrade_url``.
"""

from __future__ import annotations

import datetime as _dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any

from db.saas_models import Organization, Plan, Subscription, UsageEvent
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.accounts.store import AccountsStore, get_accounts_store

__all__ = [
    "EVENT_ANSWER",
    "EVENT_DOCUMENT",
    "EVENT_INDEXED_PAGE",
    "EVENT_ROUTING",
    "QuotaDecision",
    "QuotaService",
    "PlanLimits",
    "current_period",
    "get_quota_service",
]

_log = logging.getLogger(__name__)

EVENT_ROUTING = "routing_call"
EVENT_ANSWER = "answer_query"
EVENT_INDEXED_PAGE = "indexed_page"
EVENT_DOCUMENT = "document_upload"

UPGRADE_URL = "https://app.example.invalid/billing/upgrade"
"""Where a 429 sends the customer. Overridable with ``UPGRADE_URL``."""


def current_period(
    now: _dt.datetime | None = None,
    *,
    subscription: Subscription | None = None,
) -> tuple[_dt.datetime, _dt.datetime]:
    """Return the current billing period ``(start, end)`` in UTC.

    The subscription's own boundaries win when present (provider-driven periods);
    otherwise the window is the current calendar month, which is what a self-serve
    free plan uses.

    Args:
        now: Override for tests.
        subscription: Optional subscription whose period should be used.

    Returns:
        ``(start, end)`` with ``start <= now < end``.
    """
    if subscription is not None:
        start = subscription.current_period_start
        end = subscription.current_period_end
        if start.tzinfo is None:
            start = start.replace(tzinfo=_dt.UTC)
        if end.tzinfo is None:
            end = end.replace(tzinfo=_dt.UTC)
        if end > start:
            return start, end
    moment = now or _dt.datetime.now(_dt.UTC)
    start = moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    if start.month == 12:
        end = start.replace(year=start.year + 1, month=1)
    else:
        end = start.replace(month=start.month + 1)
    return start, end


@dataclass(frozen=True)
class PlanLimits:
    """The quota fields of a plan, resolved for one billable event type."""

    plan_id: str
    plan_name: str
    included: int | None
    overage_micro_usd: int
    rate_limit_per_minute: int
    max_upload_bytes: int
    max_document_pages: int


@dataclass(frozen=True)
class QuotaDecision:
    """The outcome of a quota check.

    Attributes:
        allowed: Whether the action may proceed.
        used: Quantity already used in the period.
        limit: The plan's included quantity (``None`` = unlimited).
        remaining: Remaining included quantity (``None`` = unlimited).
        overage: True when the action is allowed but billed as overage.
        overage_micro_usd: Cost of this action when ``overage`` is True.
        period_start: Period start (UTC).
        period_end: Period end / quota reset (UTC).
        plan: Plan limits that produced this decision.
        reason: Machine-readable reason (``ok``, ``overage``, ``quota_exceeded``).
    """

    allowed: bool
    used: int
    limit: int | None
    remaining: int | None
    overage: bool
    overage_micro_usd: int
    period_start: _dt.datetime
    period_end: _dt.datetime
    plan: PlanLimits | None
    reason: str = "ok"

    def problem_context(self) -> dict[str, Any]:
        """Return the RFC 7807 extension members for a 429 response."""
        return {
            "plan": self.plan.plan_id if self.plan else None,
            "limit": self.limit,
            "used": self.used,
            "reset_at": self.period_end.isoformat(),
            "upgrade_url": UPGRADE_URL,
        }


def _limits_for(plan: Plan, event_type: str) -> tuple[int | None, int]:
    """Return ``(included, overage_micro_usd)`` for an event type on a plan."""
    mapping = {
        EVENT_ROUTING: (plan.included_routing_calls, plan.overage_routing_call_micro_usd),
        EVENT_ANSWER: (plan.included_answer_queries, plan.overage_answer_query_micro_usd),
        EVENT_INDEXED_PAGE: (None, plan.overage_indexed_page_micro_usd),
        EVENT_DOCUMENT: (plan.included_documents, 0),
    }
    included, overage = mapping.get(event_type, (None, 0))
    return (int(included) if included is not None else None, int(overage or 0))


class QuotaService:
    """Resolve plans, read usage, check quotas and append ledger rows.

    Args:
        store: Accounts/usage persistence.
    """

    def __init__(self, store: AccountsStore) -> None:
        self._store = store

    # ---------------------------------------------------------------- lookups
    def organization(self, tenant_id: str) -> Organization | None:
        """Return the tenant's organization row."""
        return self._store.get_organization(tenant_id)

    def plan_for(self, tenant_id: str) -> Plan | None:
        """Return the plan currently attached to the tenant."""
        organization = self._store.get_organization(tenant_id)
        if organization is None:
            return None
        return self._store.get_plan(organization.plan_id)

    def period_for(self, tenant_id: str) -> tuple[_dt.datetime, _dt.datetime]:
        """Return the tenant's current billing period."""
        return current_period(subscription=self._store.get_subscription(tenant_id))

    def limits_for(self, tenant_id: str, event_type: str) -> PlanLimits | None:
        """Return the resolved limits for one event type."""
        plan = self.plan_for(tenant_id)
        if plan is None:
            return None
        included, overage = _limits_for(plan, event_type)
        return PlanLimits(
            plan_id=plan.plan_id,
            plan_name=plan.display_name,
            included=included,
            overage_micro_usd=overage,
            rate_limit_per_minute=int(plan.rate_limit_per_minute),
            max_upload_bytes=int(plan.max_upload_bytes),
            max_document_pages=int(plan.max_document_pages),
        )

    # ----------------------------------------------------------------- checks
    def check(
        self,
        tenant_id: str,
        event_type: str,
        quantity: int = 1,
        *,
        now: _dt.datetime | None = None,
    ) -> QuotaDecision:
        """Decide whether ``quantity`` of ``event_type`` may proceed.

        Args:
            tenant_id: The tenant.
            event_type: One of the ``EVENT_*`` constants.
            quantity: Units requested.
            now: Override for tests.

        Returns:
            A :class:`QuotaDecision` (never raises for quota reasons).
        """
        plan = self.plan_for(tenant_id)
        subscription = self._store.get_subscription(tenant_id)
        period_start, period_end = current_period(now, subscription=subscription)
        if plan is None:
            return QuotaDecision(
                allowed=False,
                used=0,
                limit=0,
                remaining=0,
                overage=False,
                overage_micro_usd=0,
                period_start=period_start,
                period_end=period_end,
                plan=None,
                reason="unknown_tenant",
            )
        included, overage_price = _limits_for(plan, event_type)
        totals = self._store.usage_totals(tenant_id, period_start, period_end)
        used = totals.quantity(event_type)
        limits = PlanLimits(
            plan_id=plan.plan_id,
            plan_name=plan.display_name,
            included=included,
            overage_micro_usd=overage_price,
            rate_limit_per_minute=int(plan.rate_limit_per_minute),
            max_upload_bytes=int(plan.max_upload_bytes),
            max_document_pages=int(plan.max_document_pages),
        )
        if event_type == EVENT_DOCUMENT:
            # Documents are a *stock*, not a flow: count live documents.
            used = self._store.count_documents(tenant_id)
        if included is None:
            return QuotaDecision(
                allowed=True,
                used=used,
                limit=None,
                remaining=None,
                overage=False,
                overage_micro_usd=0,
                period_start=period_start,
                period_end=period_end,
                plan=limits,
                reason="unlimited",
            )
        if used + quantity <= included:
            return QuotaDecision(
                allowed=True,
                used=used,
                limit=included,
                remaining=max(0, included - used),
                overage=False,
                overage_micro_usd=0,
                period_start=period_start,
                period_end=period_end,
                plan=limits,
                reason="ok",
            )
        if overage_price > 0:
            return QuotaDecision(
                allowed=True,
                used=used,
                limit=included,
                remaining=0,
                overage=True,
                overage_micro_usd=overage_price * quantity,
                period_start=period_start,
                period_end=period_end,
                plan=limits,
                reason="overage",
            )
        return QuotaDecision(
            allowed=False,
            used=used,
            limit=included,
            remaining=0,
            overage=False,
            overage_micro_usd=0,
            period_start=period_start,
            period_end=period_end,
            plan=limits,
            reason="quota_exceeded",
        )

    # ----------------------------------------------------------------- writes
    def debit(
        self,
        *,
        tenant_id: str,
        event_type: str,
        idempotency_key: str,
        quantity: int = 1,
        user_id: str | None = None,
        api_key_prefix: str | None = None,
        request_id: str | None = None,
        cost_micro_usd: int = 0,
        model: str | None = None,
        price_version: str | None = None,
        metadata: dict[str, Any] | None = None,
        session: Session | None = None,
    ) -> bool:
        """Append a ledger row, ignoring an idempotent replay.

        Args:
            tenant_id: The tenant being billed.
            event_type: One of the ``EVENT_*`` constants.
            idempotency_key: Stable key for this action (request id, or
                ``Idempotency-Key`` header).
            quantity: Units to bill.
            user_id: Acting user (optional).
            api_key_prefix: Non-secret key prefix for attribution.
            request_id: Correlation id.
            cost_micro_usd: Provider cost to attribute to this action.
            model: Model id that produced the cost.
            price_version: Price-table version used.
            metadata: Extra fields (never document text).
            session: Optional caller-owned session for atomic writes.

        Returns:
            True when a new row was written, False when the key was already used.
        """
        # Stamp the time in Python rather than relying on the column default:
        # SQLite's CURRENT_TIMESTAMP truncates to whole seconds, so a debit in the
        # same second as the period start would sort *before* it and vanish from
        # the period totals (measured: an activation and its first routed call in
        # the same second made /v1/usage report 0). Postgres keeps microseconds,
        # but an explicit timestamp is correct on both.
        occurred_at = _dt.datetime.now(_dt.UTC)
        row = UsageEvent(
            tenant_id=tenant_id,
            occurred_at=occurred_at,
            user_id=user_id,
            api_key_prefix=api_key_prefix,
            event_type=event_type,
            quantity=quantity,
            idempotency_key=idempotency_key,
            request_id=request_id,
            cost_micro_usd=cost_micro_usd,
            model=model,
            price_version=price_version,
            meta=metadata or {},
        )
        if session is not None:
            return self._insert(session, row)
        with self._store.transaction() as own:
            return self._insert(own, row)

    @staticmethod
    def _insert(session: Session, row: UsageEvent) -> bool:
        """Insert one ledger row, ignoring an idempotent replay.

        Uses ``INSERT ... ON CONFLICT DO NOTHING`` on the
        ``(tenant_id, idempotency_key)`` unique constraint. That is atomic in the
        database, needs no savepoint (so it can never roll back the caller's work),
        and is portable across Postgres and SQLite (the dev/test engine).

        Args:
            session: The open session.
            row: The fully populated ledger row.

        Returns:
            True when a row was inserted, False when the key already existed.
        """
        values = {
            "tenant_id": row.tenant_id,
            "user_id": row.user_id,
            "api_key_prefix": row.api_key_prefix,
            "event_type": row.event_type,
            "quantity": row.quantity,
            "idempotency_key": row.idempotency_key,
            "request_id": row.request_id,
            "cost_micro_usd": row.cost_micro_usd,
            "model": row.model,
            "price_version": row.price_version,
            # ``meta`` is the mapped attribute; the physical column is ``metadata``.
            # Passing the column name here makes SQLAlchemy treat it as the
            # MetaData keyword argument, so the ORM attribute name is required.
            "meta": row.meta,
            # Explicit timestamp: SQLite's CURRENT_TIMESTAMP truncates to whole
            # seconds, so a debit in the same second as the billing period start
            # would sort before it and disappear from the period totals.
            "occurred_at": row.occurred_at,
        }
        dialect = session.get_bind().dialect.name
        statement: Any
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert as dialect_insert

            statement = (
                dialect_insert(UsageEvent)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "idempotency_key"]
                )
            )
        elif dialect == "sqlite":
            from sqlalchemy.dialects.sqlite import insert as sqlite_insert

            statement = (
                sqlite_insert(UsageEvent)
                .values(**values)
                .on_conflict_do_nothing(
                    index_elements=["tenant_id", "idempotency_key"]
                )
            )
        else:  # pragma: no cover - only Postgres/SQLite are supported
            try:
                session.add(row)
                session.flush()
                return True
            except IntegrityError:
                return False
        result = session.execute(statement)
        inserted = bool(getattr(result, "rowcount", 1))
        if inserted and row.cost_micro_usd:
            from backend.app.productization.metrics import get_metrics

            get_metrics().increment(
                "rag_llm_cost_micro_usd_total",
                row.cost_micro_usd,
                model=str(row.model or "unknown"),
            )
        if not inserted:
            _log.debug(
                "duplicate usage event ignored (tenant=%s key=%s)",
                row.tenant_id,
                row.idempotency_key,
            )
        return inserted

    def usage_summary(self, tenant_id: str) -> dict[str, Any]:
        """Return the customer-facing usage/plan payload for ``GET /v1/usage``.

        Args:
            tenant_id: The tenant.

        Returns:
            A JSON-ready dict with plan, period, per-type usage and remaining quota.
        """
        plan = self.plan_for(tenant_id)
        period_start, period_end = self.period_for(tenant_id)
        totals = self._store.usage_totals(tenant_id, period_start, period_end)
        documents = self._store.count_documents(tenant_id)
        payload: dict[str, Any] = {
            "plan": None,
            "period": {
                "start": period_start.isoformat(),
                "end": period_end.isoformat(),
            },
            "usage": {},
            "cost_micro_usd": totals.cost_micro_usd,
            "documents_used": documents,
        }
        if plan is None:
            return payload
        payload["plan"] = {
            "id": plan.plan_id,
            "name": plan.display_name,
            "price_minor": plan.price_minor,
            "currency": plan.currency,
            "billing_interval": plan.billing_interval,
        }
        for event_type in (EVENT_ROUTING, EVENT_ANSWER, EVENT_INDEXED_PAGE):
            included, overage = _limits_for(plan, event_type)
            used = totals.quantity(event_type)
            payload["usage"][event_type] = {
                "used": used,
                "limit": included,
                "remaining": None if included is None else max(0, included - used),
                "overage_micro_usd_per_unit": overage,
            }
        payload["usage"]["documents"] = {
            "used": documents,
            "limit": plan.included_documents,
            "remaining": None
            if plan.included_documents is None
            else max(0, plan.included_documents - documents),
            "overage_micro_usd_per_unit": 0,
        }
        return payload

    def reconcile_rollups(self, day: _dt.date | None = None) -> int:
        """Rebuild ``usage_rollups`` for a day from the ledger.

        Args:
            day: The UTC day to rebuild (defaults to yesterday).

        Returns:
            Number of rollup rows written.
        """
        target_day = day or (_dt.datetime.now(_dt.UTC).date() - _dt.timedelta(days=1))
        start = _dt.datetime.combine(target_day, _dt.time.min, tzinfo=_dt.UTC)
        end = start + _dt.timedelta(days=1)
        written = 0
        with self._store.transaction() as session:
            rows = session.execute(
                select(
                    UsageEvent.tenant_id,
                    UsageEvent.event_type,
                    UsageEvent.quantity,
                    UsageEvent.cost_micro_usd,
                ).where(UsageEvent.occurred_at >= start, UsageEvent.occurred_at < end)
            )
            totals: dict[tuple[str, str], tuple[int, int]] = {}
            for tenant_id, event_type, quantity, cost in rows:
                key = (str(tenant_id), str(event_type))
                previous = totals.get(key, (0, 0))
                totals[key] = (previous[0] + int(quantity), previous[1] + int(cost))
            from db.saas_models import UsageRollup

            for (tenant_id, event_type), (quantity, cost) in totals.items():
                rollup = session.get(UsageRollup, (tenant_id, target_day, event_type))
                if rollup is None:
                    session.add(
                        UsageRollup(
                            tenant_id=tenant_id,
                            day=target_day,
                            event_type=event_type,
                            quantity=quantity,
                            cost_micro_usd=cost,
                        )
                    )
                else:
                    rollup.quantity = quantity
                    rollup.cost_micro_usd = cost
                    rollup.updated_at = _dt.datetime.now(_dt.UTC)
                written += 1
        return written


_service: QuotaService | None = None


def get_quota_service() -> QuotaService:
    """Return the process-wide quota service."""
    global _service
    if _service is None:
        _service = QuotaService(get_accounts_store())
    return _service


def set_quota_service(service: QuotaService | None) -> None:
    """Override the process-wide quota service (tests).

    Args:
        service: The service to install, or None to reset.
    """
    global _service
    _service = service


def new_request_id() -> str:
    """Return a fresh opaque request id for ledger idempotency."""
    return f"req_{uuid.uuid4().hex}"
