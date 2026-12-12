"""SQLAlchemy models for the SaaS tables added by migration 010.

These mirror ``migrations/010_tenancy_identity_metering.sql`` one-to-one and reuse
:class:`db.models.Base`, so they share the same metadata and engine as the document
store. They are kept in a separate module only so ``db/models.py`` (the Level-1 /
Level-2 structure store) stays readable.

Design invariants:
    * ``tenant_id`` is NOT NULL on every tenant-scoped row and every query filters
      on it (ADR-0006). Cross-tenant reads are therefore impossible without an
      explicit, reviewable filter.
    * Money is integer minor units (``*_minor``) or integer micro-USD
      (``*_micro_usd``) plus an ISO-4217 ``currency``. There is no float column.
    * Timestamps are timezone-aware UTC; APIs serialise them as ISO-8601.
    * ``usage_events`` is append-only and unique on
      ``(tenant_id, idempotency_key)`` so a retried request cannot double-bill
      (ADR-0009).
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from db.models import Base

__all__ = [
    "AuditLog",
    "BillingDeadLetter",
    "BillingEvent",
    "Collection",
    "CollectionDocument",
    "IngestionJob",
    "Invoice",
    "Membership",
    "OneTimeToken",
    "Organization",
    "Plan",
    "RefreshToken",
    "Subscription",
    "UsageEvent",
    "UsageRollup",
    "User",
]


class Plan(Base):
    """A data-driven plan tier (PRD section 17 hypothesis).

    Quotas are ``NULL`` when unlimited. Overage prices are micro-USD per unit and
    ``0`` means the quota is a hard stop (the request is refused with
    ``429 QUOTA_EXCEEDED``).
    """

    __tablename__ = "plans"

    plan_id: Mapped[str] = mapped_column(Text, primary_key=True)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    audience: Mapped[str] = mapped_column(Text, nullable=False)
    included_documents: Mapped[int | None] = mapped_column(Integer)
    included_storage_mb: Mapped[int | None] = mapped_column(Integer)
    included_routing_calls: Mapped[int | None] = mapped_column(BigInteger)
    included_answer_queries: Mapped[int | None] = mapped_column(BigInteger)
    price_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    billing_interval: Mapped[str] = mapped_column(Text, nullable=False, default="month")
    overage_routing_call_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    overage_indexed_page_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    overage_answer_query_micro_usd: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    max_upload_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=52_428_800)
    max_document_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=2000)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (CheckConstraint("price_minor >= 0", name="ck_plans_price_non_negative"),)


class Organization(Base):
    """A tenant: the unit that owns documents, keys, usage and a subscription."""

    __tablename__ = "organizations"

    tenant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    slug: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    plan_id: Mapped[str] = mapped_column(Text, ForeignKey("plans.plan_id"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    billing_name: Mapped[str | None] = mapped_column(Text)
    billing_address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    tax_id: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str | None] = mapped_column(Text)
    data_policy: Mapped[str] = mapped_column(Text, nullable=False, default="standard")
    residency_region: Mapped[str] = mapped_column(Text, nullable=False, default="GLOBAL")
    trial_ends_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class User(Base):
    """A person who can sign in. Belongs to exactly one organization in v1.

    ``email_normalized`` carries the unique constraint so login is case-insensitive
    without requiring the CITEXT extension (which is not available on every managed
    Postgres offering).
    """

    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    email_normalized: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str | None] = mapped_column(Text)
    email_verified_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    failed_login_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_until: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("idx_users_tenant_id", "tenant_id"),)


class Membership(Base):
    """Role binding of a user inside an organization."""

    __tablename__ = "memberships"

    membership_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)
    invited_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("tenant_id", "user_id", name="uq_memberships_tenant_user"),)


class OneTimeToken(Base):
    """A single-use token for email verification, password reset or invitation."""

    __tablename__ = "one_time_tokens"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[str | None] = mapped_column(Text)
    email: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class RefreshToken(Base):
    """A rotating refresh token, stored hashed, grouped by family (ADR-0007)."""

    __tablename__ = "refresh_tokens"

    token_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    family_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False
    )
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    expires_at: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    replaced_by: Mapped[str | None] = mapped_column(Text)
    user_agent: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_refresh_tokens_user", "user_id"),
        Index("idx_refresh_tokens_family", "family_id"),
    )


class Subscription(Base):
    """Billing state for a tenant. Exactly one row per tenant."""

    __tablename__ = "subscriptions"

    subscription_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False, unique=True
    )
    plan_id: Mapped[str] = mapped_column(Text, ForeignKey("plans.plan_id"), nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_customer_id: Mapped[str | None] = mapped_column(Text)
    provider_subscription_id: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="active")
    current_period_start: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    current_period_end: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    cancel_at_period_end: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    grace_until: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    seats: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BillingEvent(Base):
    """Processed provider webhook events (idempotency + audit in one table)."""

    __tablename__ = "billing_events"

    event_id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class BillingDeadLetter(Base):
    """A webhook that failed to apply, kept for the reconciliation job."""

    __tablename__ = "billing_dead_letters"

    dead_letter_id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[str | None] = mapped_column(Text)
    event_type: Mapped[str | None] = mapped_column(Text)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    error: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    resolved_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))


class Invoice(Base):
    """A generated invoice (tax handled by an accountant; the fields exist)."""

    __tablename__ = "invoices"

    invoice_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    provider_invoice_id: Mapped[str | None] = mapped_column(Text)
    number: Mapped[str] = mapped_column(Text, nullable=False)
    period_start: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    subtotal_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tax_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_minor: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    currency: Mapped[str] = mapped_column(Text, nullable=False, default="USD")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    line_items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list
    )
    issued_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UsageEvent(Base):
    """One billable action. Append-only; unique per tenant idempotency key."""

    __tablename__ = "usage_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str | None] = mapped_column(Text)
    api_key_prefix: Mapped[str | None] = mapped_column(Text)
    event_type: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    request_id: Mapped[str | None] = mapped_column(Text)
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    model: Mapped[str | None] = mapped_column(Text)
    price_version: Mapped[str | None] = mapped_column(Text)
    meta: Mapped[dict[str, Any]] = mapped_column("metadata", JSONB, nullable=False, default=dict)
    occurred_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "idempotency_key", name="uq_usage_events_tenant_idempotency"
        ),
        Index("idx_usage_events_tenant_time", "tenant_id", "occurred_at"),
        Index("idx_usage_events_tenant_type_time", "tenant_id", "event_type", "occurred_at"),
    )


class UsageRollup(Base):
    """Daily usage aggregate derived from :class:`UsageEvent` (never authoritative)."""

    __tablename__ = "usage_rollups"

    tenant_id: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[_dt.date] = mapped_column(Date, primary_key=True)
    event_type: Mapped[str] = mapped_column(Text, primary_key=True)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_micro_usd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class AuditLog(Base):
    """Security-relevant event trail (no document text, no PII values)."""

    __tablename__ = "audit_log"

    audit_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str | None] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, nullable=False, default="ok")
    request_id: Mapped[str | None] = mapped_column(Text)
    ip_hash: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Collection(Base):
    """A named group of documents that can be routed as a corpus (Phase 5.2)."""

    __tablename__ = "collections"

    collection_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_collections_tenant_name"),)


class CollectionDocument(Base):
    """Membership of a document in a collection."""

    __tablename__ = "collection_documents"

    collection_id: Mapped[str] = mapped_column(
        Text, ForeignKey("collections.collection_id", ondelete="CASCADE"), primary_key=True
    )
    doc_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    added_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class IngestionJob(Base):
    """An asynchronous ingestion job, claimed with ``FOR UPDATE SKIP LOCKED``."""

    __tablename__ = "ingestion_jobs"

    job_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        Text, ForeignKey("organizations.tenant_id", ondelete="CASCADE"), nullable=False
    )
    doc_id: Mapped[str | None] = mapped_column(Text)
    filename: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued")
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    stage: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    payload_ref: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    locked_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(Text)
    webhook_url: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    started_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("idx_ingestion_jobs_tenant", "tenant_id", "created_at"),
    )
