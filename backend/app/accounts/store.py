"""Persistence for accounts, plans, subscriptions, keys and usage.

Synchronous SQLAlchemy, matching the existing ``DatabaseApiKeyStore`` convention
(the FastAPI endpoints that use it are plain ``def`` handlers, so FastAPI runs them
in its threadpool and the event loop is never blocked).

Every tenant-scoped read takes ``tenant_id`` as its first argument and filters on
it in SQL. There is no method that returns another tenant's row without the caller
naming that tenant, which is what makes the IDOR tests possible to write as a
one-liner per endpoint (ADR-0006).
"""

from __future__ import annotations

import datetime as _dt
import logging
import uuid
from collections.abc import Iterator
from contextlib import AbstractContextManager as _GeneratorContextManager
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from db.models import ApiKey
from db.saas_models import (
    AuditLog,
    Membership,
    OneTimeToken,
    Organization,
    Plan,
    RefreshToken,
    Subscription,
    UsageEvent,
    User,
)
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.settings import get_settings

__all__ = [
    "AccountsStore",
    "ApiKeyView",
    "UsageTotals",
    "get_accounts_store",
]

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApiKeyView:
    """A safe projection of an API key row (never includes the digest)."""

    key_id: str
    tenant_id: str
    name: str | None
    prefix: str | None
    scopes: list[str]
    subject: str
    active: bool
    created_at: _dt.datetime
    last_used_at: _dt.datetime | None
    revoked_at: _dt.datetime | None


@dataclass(frozen=True)
class UsageTotals:
    """Usage totals for one billing period, by event type."""

    by_type: dict[str, int]
    cost_micro_usd: int
    period_start: _dt.datetime
    period_end: _dt.datetime

    def quantity(self, event_type: str) -> int:
        """Return the billed quantity for one event type."""
        return int(self.by_type.get(event_type, 0))


class AccountsStore:
    """SQLAlchemy implementation of the account/plan/usage persistence port.

    Args:
        engine: A SQLAlchemy engine (tests pass an in-memory SQLite engine).
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    @classmethod
    def from_settings(cls) -> AccountsStore:
        """Build a store from ``DATABASE_SYNC_URL`` (or SQLite when unset).

        Returns:
            A configured store.
        """
        settings = get_settings()
        url = settings.database_sync_url or "sqlite:///./.local/rag.db"
        if url.startswith("sqlite"):
            engine = create_engine(
                url, connect_args={"check_same_thread": False}, future=True
            )
        else:
            engine = create_engine(url, pool_pre_ping=True, pool_size=5, future=True)
        return cls(engine)

    @contextmanager
    def _session(self) -> Iterator[Session]:
        """Yield a session, committing on success and rolling back on error."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def transaction(self) -> _GeneratorContextManager[Session]:
        """Return a session context manager for multi-row atomic writes.

        Returns:
            A context manager yielding a :class:`Session`; it commits on success
            and rolls back on any exception, so a signup can never leave a tenant
            without its owner user.
        """
        return self._session()

    # ------------------------------------------------------------------ plans
    def get_plan(self, plan_id: str, session: Session | None = None) -> Plan | None:
        """Return a plan by id, or None."""
        if session is not None:
            return session.get(Plan, plan_id)
        with self._session() as own:
            return own.get(Plan, plan_id)

    def list_plans(self, audience: str | None = None) -> list[Plan]:
        """Return plans ordered for display, optionally filtered by audience."""
        with self._session() as session:
            statement = select(Plan).order_by(Plan.sort_order)
            if audience:
                statement = statement.where(Plan.audience == audience)
            return list(session.scalars(statement))

    # ---------------------------------------------------------- organizations
    def create_organization(
        self,
        session: Session,
        *,
        name: str,
        slug: str,
        plan_id: str,
        country: str | None = None,
    ) -> Organization:
        """Insert an organization (tenant) row."""
        organization = Organization(
            tenant_id=f"tn_{uuid.uuid4().hex[:20]}",
            name=name,
            slug=slug,
            plan_id=plan_id,
            country=country,
        )
        session.add(organization)
        session.flush()
        return organization

    def get_organization(self, tenant_id: str) -> Organization | None:
        """Return an organization by id, or None."""
        with self._session() as session:
            return session.get(Organization, tenant_id)

    def slug_exists(self, slug: str) -> bool:
        """Return True when an organization already uses ``slug``."""
        with self._session() as session:
            return bool(
                session.scalar(select(func.count()).select_from(Organization).where(
                    Organization.slug == slug
                ))
            )

    def update_organization_plan(
        self, tenant_id: str, plan_id: str, session: Session | None = None
    ) -> None:
        """Point an organization at a different plan.

        Args:
            tenant_id: The organization to change.
            plan_id: The plan it should move to.
            session: Optional caller-owned session (used by the billing state
                machine so a plan change and its ledger row commit atomically).
        """
        now = _dt.datetime.now(_dt.UTC)
        statement = (
            update(Organization)
            .where(Organization.tenant_id == tenant_id)
            .values(plan_id=plan_id, updated_at=now)
        )
        if session is not None:
            session.execute(statement)
            return
        with self._session() as own:
            own.execute(statement)

    def set_organization_status(self, tenant_id: str, status: str) -> None:
        """Suspend or reactivate a tenant (operator action)."""
        with self._session() as session:
            session.execute(
                update(Organization)
                .where(Organization.tenant_id == tenant_id)
                .values(status=status, updated_at=_dt.datetime.now(_dt.UTC))
            )

    def list_organizations(self, limit: int = 100) -> list[Organization]:
        """Return organizations for the operator CLI."""
        with self._session() as session:
            return list(
                session.scalars(
                    select(Organization).order_by(Organization.created_at.desc()).limit(limit)
                )
            )

    # ---------------------------------------------------------------- users
    def create_user(
        self,
        session: Session,
        *,
        tenant_id: str,
        email: str,
        password_hash: str,
        display_name: str | None,
        role: str = "owner",
    ) -> User:
        """Insert a user plus its membership row."""
        user = User(
            user_id=f"usr_{uuid.uuid4().hex[:20]}",
            tenant_id=tenant_id,
            email=email,
            email_normalized=email.strip().lower(),
            password_hash=password_hash,
            display_name=display_name,
        )
        session.add(user)
        session.flush()
        session.add(
            Membership(
                membership_id=f"mem_{uuid.uuid4().hex[:20]}",
                tenant_id=tenant_id,
                user_id=user.user_id,
                role=role,
            )
        )
        session.flush()
        return user

    def get_user_by_email(self, email: str) -> User | None:
        """Return a user by case-insensitive email, or None."""
        with self._session() as session:
            return session.scalar(
                select(User).where(User.email_normalized == email.strip().lower())
            )

    def get_user(self, user_id: str) -> User | None:
        """Return a user by id, or None."""
        with self._session() as session:
            return session.get(User, user_id)

    def get_membership(self, tenant_id: str, user_id: str) -> Membership | None:
        """Return the membership binding a user to a tenant, or None."""
        with self._session() as session:
            return session.scalar(
                select(Membership).where(
                    Membership.tenant_id == tenant_id, Membership.user_id == user_id
                )
            )

    def list_members(self, tenant_id: str) -> list[tuple[User, Membership]]:
        """Return the members of a tenant with their roles."""
        with self._session() as session:
            rows = session.execute(
                select(User, Membership)
                .join(Membership, Membership.user_id == User.user_id)
                .where(Membership.tenant_id == tenant_id)
                .order_by(Membership.created_at)
            )
            return [(user, membership) for user, membership in rows]

    def update_member_role(self, tenant_id: str, user_id: str, role: str) -> None:
        """Change a member's role inside one tenant."""
        with self._session() as session:
            session.execute(
                update(Membership)
                .where(Membership.tenant_id == tenant_id, Membership.user_id == user_id)
                .values(role=role)
            )

    def remove_member(self, tenant_id: str, user_id: str) -> None:
        """Remove a member from a tenant (their documents stay with the tenant)."""
        with self._session() as session:
            membership = session.scalar(
                select(Membership).where(
                    Membership.tenant_id == tenant_id, Membership.user_id == user_id
                )
            )
            if membership is not None:
                session.delete(membership)

    def mark_email_verified(self, user_id: str) -> None:
        """Stamp the email-verification timestamp."""
        with self._session() as session:
            session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(
                    email_verified_at=_dt.datetime.now(_dt.UTC),
                    updated_at=_dt.datetime.now(_dt.UTC),
                )
            )

    def set_password_hash(self, user_id: str, password_hash: str) -> None:
        """Replace a user's password hash (reset flow)."""
        with self._session() as session:
            session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(password_hash=password_hash, updated_at=_dt.datetime.now(_dt.UTC))
            )

    def record_login_failure(self, user: User, threshold: int, window: _dt.timedelta) -> bool:
        """Increment the failure counter and lock the account when it crosses ``threshold``.

        Args:
            user: The user that failed to authenticate.
            threshold: Failures allowed inside the window.
            window: Lock duration once the threshold is crossed.

        Returns:
            True when the account is now locked.
        """
        with self._session() as session:
            row = session.get(User, user.user_id)
            if row is None:
                return False
            row.failed_login_count += 1
            locked = False
            if row.failed_login_count >= threshold:
                row.locked_until = _dt.datetime.now(_dt.UTC) + window
                row.failed_login_count = 0
                locked = True
            return locked

    def record_login_success(self, user_id: str) -> None:
        """Clear the failure counter and stamp the login time."""
        now = _dt.datetime.now(_dt.UTC)
        with self._session() as session:
            session.execute(
                update(User)
                .where(User.user_id == user_id)
                .values(
                    failed_login_count=0,
                    locked_until=None,
                    last_login_at=now,
                    updated_at=now,
                )
            )

    # ------------------------------------------------------- one-time tokens
    def issue_one_time_token(
        self,
        *,
        purpose: str,
        tenant_id: str,
        token_hash: str,
        expires_at: _dt.datetime,
        user_id: str | None = None,
        email: str | None = None,
    ) -> None:
        """Persist a single-use token digest."""
        with self._session() as session:
            session.add(
                OneTimeToken(
                    token_hash=token_hash,
                    purpose=purpose,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    email=email,
                    expires_at=expires_at,
                )
            )

    def consume_one_time_token(self, token_hash: str, purpose: str) -> OneTimeToken | None:
        """Return and consume a matching unexpired token, or None."""
        now = _dt.datetime.now(_dt.UTC)
        with self._session() as session:
            token = session.get(OneTimeToken, token_hash)
            if token is None or token.purpose != purpose:
                return None
            expires_at = token.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=_dt.UTC)
            if token.consumed_at is not None or expires_at < now:
                return None
            token.consumed_at = now
            session.flush()
            return token

    # ------------------------------------------------------ refresh tokens
    def store_refresh_token(
        self,
        *,
        token_hash: str,
        family_id: str,
        user_id: str,
        tenant_id: str,
        expires_at: _dt.datetime,
        user_agent: str | None = None,
    ) -> None:
        """Persist a refresh-token digest."""
        with self._session() as session:
            session.add(
                RefreshToken(
                    token_hash=token_hash,
                    family_id=family_id,
                    user_id=user_id,
                    tenant_id=tenant_id,
                    expires_at=expires_at,
                    user_agent=(user_agent or "")[:200] or None,
                )
            )

    def get_refresh_token(self, token_hash: str) -> RefreshToken | None:
        """Return a refresh-token row, or None."""
        with self._session() as session:
            return session.get(RefreshToken, token_hash)

    def revoke_refresh_family(self, family_id: str) -> int:
        """Revoke every token in a family (reuse detection / logout-everywhere).

        Returns:
            Number of tokens revoked.
        """
        now = _dt.datetime.now(_dt.UTC)
        with self._session() as session:
            rows = list(
                session.scalars(
                    select(RefreshToken).where(
                        RefreshToken.family_id == family_id,
                        RefreshToken.revoked_at.is_(None),
                    )
                )
            )
            for row in rows:
                row.revoked_at = now
            return len(rows)

    def mark_refresh_rotated(self, token_hash: str, replaced_by: str) -> None:
        """Mark a refresh token as used and link its successor."""
        with self._session() as session:
            session.execute(
                update(RefreshToken)
                .where(RefreshToken.token_hash == token_hash)
                .values(revoked_at=_dt.datetime.now(_dt.UTC), replaced_by=replaced_by)
            )

    # ----------------------------------------------------------- API keys
    def create_api_key(
        self,
        *,
        key_hash: str,
        tenant_id: str,
        subject: str,
        name: str,
        prefix: str,
        scopes: list[str],
        created_by: str | None,
    ) -> None:
        """Insert a hashed API key.

        Raises:
            ValueError: When the digest already exists (astronomically unlikely, but
                surfaced rather than swallowed).
        """
        with self._session() as session:
            session.add(
                ApiKey(
                    key_hash=key_hash,
                    tenant_id=tenant_id,
                    subject=subject,
                    name=name,
                    prefix=prefix,
                    scopes=scopes,
                    created_by=created_by,
                    active=True,
                )
            )
            try:
                session.flush()
            except IntegrityError as exc:  # pragma: no cover - hash collision
                raise ValueError("api key already exists") from exc

    def list_api_keys(self, tenant_id: str) -> list[ApiKeyView]:
        """Return the tenant's API keys (metadata only, never the digest)."""
        with self._session() as session:
            rows = session.scalars(
                select(ApiKey)
                .where(ApiKey.tenant_id == tenant_id)
                .order_by(ApiKey.created_at.desc())
            )
            return [
                ApiKeyView(
                    key_id=row.subject,
                    tenant_id=row.tenant_id,
                    name=row.name,
                    prefix=row.prefix,
                    scopes=list(row.scopes or []),
                    subject=row.subject,
                    active=bool(row.active),
                    created_at=row.created_at,
                    last_used_at=row.last_used_at,
                    revoked_at=row.revoked_at,
                )
                for row in rows
            ]

    def revoke_api_key(self, tenant_id: str, key_id: str) -> bool:
        """Revoke one key. Returns False when it does not belong to the tenant."""
        now = _dt.datetime.now(_dt.UTC)
        with self._session() as session:
            result = session.execute(
                update(ApiKey)
                .where(ApiKey.tenant_id == tenant_id, ApiKey.subject == key_id)
                .values(active=False, revoked_at=now)
            )
            return bool(getattr(result, "rowcount", 0))

    def touch_api_key(self, key_hash: str) -> None:
        """Record last use (best-effort; never blocks the request)."""
        try:
            with self._session() as session:
                session.execute(
                    update(ApiKey)
                    .where(ApiKey.key_hash == key_hash)
                    .values(last_used_at=_dt.datetime.now(_dt.UTC))
                )
        except Exception:  # noqa: BLE001 - telemetry must not fail a request
            _log.debug("could not update api key last_used_at", exc_info=True)

    # -------------------------------------------------------- subscriptions
    def get_subscription(self, tenant_id: str) -> Subscription | None:
        """Return the tenant's subscription, or None."""
        with self._session() as session:
            return session.scalar(
                select(Subscription).where(Subscription.tenant_id == tenant_id)
            )

    def upsert_subscription(self, session: Session, **values: Any) -> Subscription:
        """Insert or update the tenant's subscription inside the caller's session."""
        tenant_id = str(values["tenant_id"])
        existing = session.scalar(
            select(Subscription).where(Subscription.tenant_id == tenant_id)
        )
        if existing is None:
            subscription = Subscription(**values)
            session.add(subscription)
            session.flush()
            return subscription
        for key, value in values.items():
            setattr(existing, key, value)
        existing.updated_at = _dt.datetime.now(_dt.UTC)
        session.flush()
        return existing

    # ---------------------------------------------------------------- usage
    def usage_totals(
        self, tenant_id: str, period_start: _dt.datetime, period_end: _dt.datetime
    ) -> UsageTotals:
        """Return billed quantities and cost for one period.

        Args:
            tenant_id: The tenant.
            period_start: Inclusive start (UTC).
            period_end: Exclusive end (UTC).

        Returns:
            A :class:`UsageTotals`.
        """
        with self._session() as session:
            # SQLite has no timezone-aware storage: a tz-aware bound parameter is
            # rendered with a "+00:00" suffix, which breaks the string comparison
            # against the naive UTC values that now() writes. Normalise to naive
            # UTC for SQLite only, so the dev stack and Postgres agree on which
            # rows fall inside a billing period.
            start_bound, end_bound = period_start, period_end
            if session.get_bind().dialect.name == "sqlite":
                start_bound = period_start.replace(tzinfo=None)
                end_bound = period_end.replace(tzinfo=None)
            rows = session.execute(
                select(
                    UsageEvent.event_type,
                    func.coalesce(func.sum(UsageEvent.quantity), 0),
                    func.coalesce(func.sum(UsageEvent.cost_micro_usd), 0),
                )
                .where(
                    UsageEvent.tenant_id == tenant_id,
                    UsageEvent.occurred_at >= start_bound,
                    UsageEvent.occurred_at < end_bound,
                )
                .group_by(UsageEvent.event_type)
            )
            by_type: dict[str, int] = {}
            cost = 0
            for event_type, quantity, row_cost in rows:
                by_type[str(event_type)] = int(quantity)
                cost += int(row_cost)
            return UsageTotals(
                by_type=by_type,
                cost_micro_usd=cost,
                period_start=period_start,
                period_end=period_end,
            )

    def count_documents(self, tenant_id: str) -> int:
        """Return the number of live documents a tenant owns."""
        from db.models import Document

        with self._session() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(Document)
                    .where(
                        Document.tenant_id == tenant_id,
                        Document.tombstoned_at.is_(None),
                    )
                )
                or 0
            )

    # ---------------------------------------------------------------- audit
    def audit(
        self,
        *,
        action: str,
        tenant_id: str | None = None,
        actor: str | None = None,
        target: str | None = None,
        outcome: str = "ok",
        request_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        """Append an audit-log row (best-effort; never raises to the caller)."""
        try:
            with self._session() as session:
                session.add(
                    AuditLog(
                        tenant_id=tenant_id,
                        actor=actor,
                        action=action,
                        target=target,
                        outcome=outcome,
                        request_id=request_id,
                        detail=detail or {},
                    )
                )
        except Exception:  # noqa: BLE001 - auditing must not fail a request
            _log.warning("audit write failed for action=%s", action, exc_info=True)


_store: AccountsStore | None = None


def get_accounts_store() -> AccountsStore:
    """Return the process-wide accounts store (built once)."""
    global _store
    if _store is None:
        _store = AccountsStore.from_settings()
    return _store


def set_accounts_store(store: AccountsStore | None) -> None:
    """Override the process-wide store (tests).

    Args:
        store: The store to install, or None to reset.
    """
    global _store
    _store = store
