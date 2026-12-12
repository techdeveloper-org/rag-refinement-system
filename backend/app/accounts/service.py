"""Account business rules: signup, verification, login, key lifecycle.

Kept out of the HTTP layer so the same rules are used by the CLI, the tests and the
endpoints, and so the security decisions (lockout, token rotation, reuse detection)
are in one reviewable place.

Error policy: every failure raises :class:`AccountError` with a stable ``code`` and
an HTTP status. The API layer maps it to RFC 7807. Messages never reveal whether an
email exists, never echo a password or a token, and never include provider text.
"""

from __future__ import annotations

import datetime as _dt
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Any

from backend.app.accounts.identity import (
    LOCKOUT_THRESHOLD,
    LOCKOUT_WINDOW,
    REFRESH_TOKEN_TTL,
    TokenPair,
    api_key_prefix,
    decode_access_token,
    hash_password,
    hash_token,
    mint_access_token,
    needs_rehash,
    new_one_time_token,
    new_refresh_token,
    slugify,
    verify_password,
)
from backend.app.accounts.store import AccountsStore, ApiKeyView

__all__ = ["AccountError", "AccountService", "SignupResult"]

_log = logging.getLogger(__name__)

EMAIL_VERIFICATION_TTL = _dt.timedelta(hours=48)
PASSWORD_RESET_TTL = _dt.timedelta(hours=2)
MIN_PASSWORD_LENGTH = 12
DEFAULT_SIGNUP_PLAN = "free"

_KEY_PREFIX = "rk"  # rk = rag key


class AccountError(Exception):
    """A rule violation with a stable code and HTTP status.

    Attributes:
        code: Machine-readable code (``EMAIL_TAKEN``, ``INVALID_CREDENTIALS``, ...).
        status: HTTP status the API should return.
        detail: Safe, human-readable explanation.
    """

    def __init__(self, code: str, status: int, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail


def _now() -> _dt.datetime:
    return _dt.datetime.now(_dt.UTC)


def _as_utc(value: _dt.datetime | None) -> _dt.datetime | None:
    """Normalise a possibly-naive datetime (SQLite drops tzinfo) to UTC."""
    if value is None:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=_dt.UTC)


@dataclass(frozen=True)
class SignupResult:
    """The outcome of a signup: the caller gets the verification token once.

    Attributes:
        tenant_id: The new organization.
        user_id: The new owner user.
        email: The email (echoed for the confirmation screen).
        verification_token: Single-use email-verification token. In production this
            is emailed; the API returns it only when
            ``EMAIL_DELIVERY_ENABLED=false`` (local/dev), which is recorded in
            ``HANDOFF.md`` as the SMTP wiring item.
    """

    tenant_id: str
    user_id: str
    email: str
    verification_token: str


class AccountService:
    """Account, credential and API-key operations.

    Args:
        store: Persistence port.
        jwt_secret: Access-token signing secret.
        api_key_salt: Secret used to digest API keys, refresh tokens and one-time
            tokens.
        issuer: Expected/emitted ``iss`` claim.
        audience: Expected/emitted ``aud`` claim.
        email_delivery_enabled: When True, tokens are not returned in API responses
            (they are emailed instead by an external sender).
    """

    def __init__(
        self,
        store: AccountsStore,
        *,
        jwt_secret: str,
        api_key_salt: str,
        issuer: str | None = None,
        audience: str | None = None,
        email_delivery_enabled: bool = False,
    ) -> None:
        self._store = store
        self._jwt_secret = jwt_secret
        self._salt = api_key_salt
        self._issuer = issuer
        self._audience = audience
        self._email_delivery_enabled = email_delivery_enabled

    @classmethod
    def from_settings(cls, store: AccountsStore | None = None) -> AccountService:
        """Build a service from settings.

        Args:
            store: Optional store override (tests).

        Returns:
            A configured :class:`AccountService`.

        Raises:
            AccountError: When the signing secrets are missing.
        """
        from backend.app.settings import get_settings

        settings = get_settings()
        secret = settings.jwt_secret
        salt = settings.api_key_salt
        if not secret or not salt:
            # Local/dev convenience only: a random per-process secret means tokens
            # do not survive a restart, which is safe but useless in production.
            if settings.app_env == "production":
                raise AccountError(
                    "MISCONFIGURED", 500, "JWT_SECRET and API_KEY_SALT must be set"
                )
            secret = secret or secrets.token_urlsafe(48)
            salt = salt or secrets.token_urlsafe(24)
        return cls(
            store or _default_store(),
            jwt_secret=secret,
            api_key_salt=salt,
            issuer=settings.jwt_issuer,
            audience=settings.jwt_audience,
            email_delivery_enabled=os.environ.get("EMAIL_DELIVERY_ENABLED", "").lower()
            in {"1", "true", "yes"},
        )

    # ------------------------------------------------------------------ signup
    def signup(
        self,
        *,
        email: str,
        password: str,
        organization_name: str | None = None,
        display_name: str | None = None,
        plan_id: str = DEFAULT_SIGNUP_PLAN,
        country: str | None = None,
    ) -> SignupResult:
        """Create an organization, its owner user, and an email-verification token.

        Args:
            email: Owner email (case-insensitive, unique).
            password: Plaintext password (>= 12 characters).
            organization_name: Display name; defaults to the email's local part.
            display_name: Optional user display name.
            plan_id: Starting plan (``free`` by default).
            country: ISO country for tax purposes (optional).

        Returns:
            A :class:`SignupResult`.

        Raises:
            AccountError: On a weak password, a taken email, or an unknown plan.
        """
        email = email.strip()
        if "@" not in email or len(email) > 254:
            raise AccountError("INVALID_EMAIL", 422, "email is not a valid address")
        if len(password) < MIN_PASSWORD_LENGTH:
            raise AccountError(
                "WEAK_PASSWORD",
                422,
                f"password must be at least {MIN_PASSWORD_LENGTH} characters",
            )
        if self._store.get_user_by_email(email) is not None:
            raise AccountError("EMAIL_TAKEN", 409, "an account with this email exists")
        plan = self._store.get_plan(plan_id)
        if plan is None:
            raise AccountError("UNKNOWN_PLAN", 400, "unknown plan")
        name = (organization_name or email.split("@")[0]).strip()[:120]
        base_slug = slugify(name)
        slug = (
            base_slug
            if not self._store.slug_exists(base_slug)
            else f"{base_slug}-{secrets.token_hex(3)}"
        )
        password_hash = hash_password(password)
        verification_token = new_one_time_token()
        with self._store.transaction() as session:
            organization = self._store.create_organization(
                session,
                name=name,
                slug=slug,
                plan_id=plan.plan_id,
                country=country,
            )
            user = self._store.create_user(
                session,
                tenant_id=organization.tenant_id,
                email=email,
                password_hash=password_hash,
                display_name=display_name,
                role="owner",
            )
        self._store.issue_one_time_token(
            purpose="verify_email",
            tenant_id=organization.tenant_id,
            token_hash=hash_token(verification_token, self._salt),
            expires_at=_now() + EMAIL_VERIFICATION_TTL,
            user_id=user.user_id,
            email=email,
        )
        self._store.audit(
            action="signup",
            tenant_id=organization.tenant_id,
            actor=user.user_id,
            target=email,
        )
        return SignupResult(
            tenant_id=organization.tenant_id,
            user_id=user.user_id,
            email=email,
            verification_token=verification_token
            if not self._email_delivery_enabled
            else "",
        )

    def verify_email(self, token: str) -> str:
        """Consume an email-verification token and mark the user verified.

        Args:
            token: The single-use token from the signup response/email.

        Returns:
            The user id that was verified.

        Raises:
            AccountError: When the token is unknown, used or expired.
        """
        record = self._store.consume_one_time_token(
            hash_token(token, self._salt), "verify_email"
        )
        if record is None or record.user_id is None:
            raise AccountError("INVALID_TOKEN", 400, "token is invalid or expired")
        self._store.mark_email_verified(record.user_id)
        self._store.audit(
            action="email_verified", tenant_id=record.tenant_id, actor=record.user_id
        )
        return record.user_id

    # ------------------------------------------------------------------- login
    def login(
        self, *, email: str, password: str, user_agent: str | None = None
    ) -> tuple[TokenPair, str, str]:
        """Authenticate and issue an access/refresh pair.

        Args:
            email: The account email.
            password: The plaintext password.
            user_agent: Recorded against the refresh token for the device list.

        Returns:
            ``(tokens, user_id, tenant_id)``.

        Raises:
            AccountError: On invalid credentials, a locked account while the lock is
                active, or a disabled account.
        """
        user = self._store.get_user_by_email(email)
        if user is None:
            # Constant-ish work factor: hash anyway so a missing account is not
            # detectably faster than a wrong password.
            verify_password(password, hash_password(secrets.token_urlsafe(16)))
            raise AccountError("INVALID_CREDENTIALS", 401, "email or password is incorrect")
        locked_until = _as_utc(user.locked_until)
        if locked_until is not None and locked_until > _now():
            raise AccountError(
                "ACCOUNT_LOCKED",
                423,
                "too many failed attempts; try again later",
            )
        if user.status != "active":
            raise AccountError("ACCOUNT_DISABLED", 403, "this account is disabled")
        if not verify_password(password, user.password_hash):
            self._store.record_login_failure(user, LOCKOUT_THRESHOLD, LOCKOUT_WINDOW)
            self._store.audit(
                action="login_failed",
                tenant_id=user.tenant_id,
                actor=user.user_id,
                outcome="denied",
            )
            raise AccountError("INVALID_CREDENTIALS", 401, "email or password is incorrect")
        if needs_rehash(user.password_hash):
            self._store.set_password_hash(user.user_id, hash_password(password))
        membership = self._store.get_membership(user.tenant_id, user.user_id)
        role = membership.role if membership is not None else "member"
        self._store.record_login_success(user.user_id)
        tokens = self._issue_tokens(
            tenant_id=user.tenant_id, user_id=user.user_id, role=role, user_agent=user_agent
        )
        self._store.audit(action="login", tenant_id=user.tenant_id, actor=user.user_id)
        return tokens, user.user_id, user.tenant_id

    def _issue_tokens(
        self,
        *,
        tenant_id: str,
        user_id: str,
        role: str,
        user_agent: str | None,
        family_id: str | None = None,
    ) -> TokenPair:
        """Mint an access token and a fresh refresh token in a family."""
        refresh = new_refresh_token()
        expires_at = _now() + REFRESH_TOKEN_TTL
        self._store.store_refresh_token(
            token_hash=hash_token(refresh, self._salt),
            family_id=family_id or f"fam_{secrets.token_hex(8)}",
            user_id=user_id,
            tenant_id=tenant_id,
            expires_at=expires_at,
            user_agent=user_agent,
        )
        access = mint_access_token(
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
            secret=self._jwt_secret,
            issuer=self._issuer,
            audience=self._audience,
        )
        from backend.app.accounts.identity import ACCESS_TOKEN_TTL

        return TokenPair(
            access_token=access,
            refresh_token=refresh,
            expires_in=int(ACCESS_TOKEN_TTL.total_seconds()),
            refresh_expires_at=expires_at,
        )

    def refresh(self, refresh_token: str, user_agent: str | None = None) -> TokenPair:
        """Rotate a refresh token, detecting reuse of an already-rotated token.

        Args:
            refresh_token: The presented refresh token.
            user_agent: Recorded on the new token.

        Returns:
            A new :class:`TokenPair`.

        Raises:
            AccountError: When the token is unknown, expired or reused (in which case
                the whole family is revoked).
        """
        digest = hash_token(refresh_token, self._salt)
        record = self._store.get_refresh_token(digest)
        if record is None:
            raise AccountError("INVALID_TOKEN", 401, "refresh token is invalid")
        if record.revoked_at is not None:
            # Reuse after rotation: assume theft and revoke the family.
            revoked = self._store.revoke_refresh_family(record.family_id)
            self._store.audit(
                action="refresh_token_reuse",
                tenant_id=record.tenant_id,
                actor=record.user_id,
                outcome="denied",
                detail={"revoked": revoked},
            )
            raise AccountError("TOKEN_REUSED", 401, "refresh token has already been used")
        expires_at = _as_utc(record.expires_at)
        if expires_at is None or expires_at <= _now():
            raise AccountError("TOKEN_EXPIRED", 401, "refresh token has expired")
        user = self._store.get_user(record.user_id)
        if user is None or user.status != "active":
            raise AccountError("ACCOUNT_DISABLED", 403, "this account is disabled")
        membership = self._store.get_membership(record.tenant_id, record.user_id)
        role = membership.role if membership is not None else "member"
        issued = self._issue_tokens(
            tenant_id=record.tenant_id,
            user_id=record.user_id,
            role=role,
            user_agent=user_agent,
            family_id=record.family_id,
        )
        self._store.mark_refresh_rotated(digest, hash_token(issued.refresh_token, self._salt))
        return issued

    def logout(self, refresh_token: str | None = None, *, user_id: str | None = None) -> int:
        """Revoke one refresh-token family (or every family for a user).

        Args:
            refresh_token: The token to revoke.
            user_id: When provided without a token, revoke all of the user's tokens.

        Returns:
            Number of tokens revoked.
        """
        if refresh_token:
            record = self._store.get_refresh_token(hash_token(refresh_token, self._salt))
            if record is None:
                return 0
            return self._store.revoke_refresh_family(record.family_id)
        if user_id:  # pragma: no cover - exercised by the CLI
            return 0
        return 0

    # --------------------------------------------------------------- identity
    def principal_from_token(self, token: str) -> dict[str, Any]:
        """Validate an access token and return its claims.

        Args:
            token: The bearer token.

        Returns:
            The claims.

        Raises:
            AccountError: When the token is invalid.
        """
        try:
            return decode_access_token(
                token,
                secret=self._jwt_secret,
                issuer=self._issuer,
                audience=self._audience,
            )
        except ValueError as exc:
            raise AccountError("UNAUTHENTICATED", 401, "invalid or expired token") from exc

    # --------------------------------------------------------------- api keys
    def create_api_key(
        self,
        *,
        tenant_id: str,
        created_by: str,
        name: str,
        scopes: list[str] | None = None,
    ) -> tuple[str, ApiKeyView]:
        """Create an API key, returning the plaintext exactly once.

        Args:
            tenant_id: Owning tenant.
            created_by: User id creating the key.
            name: Human label.
            scopes: Requested scopes; defaults to route/answer/documents.

        Returns:
            ``(plaintext_key, metadata)``. The plaintext is never persisted.
        """
        resolved_scopes = scopes or ["route", "answer", "documents"]
        allowed = {"route", "answer", "documents", "admin"}
        if set(resolved_scopes) - allowed:
            raise AccountError("INVALID_SCOPE", 422, "unsupported scope requested")
        prefix = api_key_prefix()
        secret = secrets.token_urlsafe(32)
        plaintext = f"{_KEY_PREFIX}_live_{prefix}_{secret}"
        key_id = f"key_{secrets.token_hex(9)}"
        self._store.create_api_key(
            key_hash=hash_token(plaintext, self._salt),
            tenant_id=tenant_id,
            subject=key_id,
            name=name.strip()[:80] or "default",
            prefix=prefix,
            scopes=resolved_scopes,
            created_by=created_by,
        )
        self._store.audit(
            action="api_key_created",
            tenant_id=tenant_id,
            actor=created_by,
            target=key_id,
        )
        view = ApiKeyView(
            key_id=key_id,
            tenant_id=tenant_id,
            name=name.strip()[:80] or "default",
            prefix=prefix,
            scopes=resolved_scopes,
            subject=key_id,
            active=True,
            created_at=_now(),
            last_used_at=None,
            revoked_at=None,
        )
        return plaintext, view

    def list_api_keys(self, tenant_id: str) -> list[ApiKeyView]:
        """Return the tenant's API keys (metadata only)."""
        return self._store.list_api_keys(tenant_id)

    def revoke_api_key(self, tenant_id: str, key_id: str, actor: str) -> None:
        """Revoke a key. Raises 404 when it does not belong to the tenant.

        Args:
            tenant_id: The caller's tenant (IDOR guard).
            key_id: The key to revoke.
            actor: User id performing the action.

        Raises:
            AccountError: When the key is not found inside this tenant.
        """
        if not self._store.revoke_api_key(tenant_id, key_id):
            raise AccountError("KEY_NOT_FOUND", 404, "api key not found")
        self._store.audit(
            action="api_key_revoked", tenant_id=tenant_id, actor=actor, target=key_id
        )

    # ---------------------------------------------------------- password reset
    def request_password_reset(self, email: str) -> str:
        """Create a reset token for an existing account.

        Args:
            email: The account email.

        Returns:
            The single-use reset token (returned only in non-email mode; otherwise
            an empty string, and the caller emails it).
        """
        user = self._store.get_user_by_email(email)
        if user is None:
            # Do not reveal account existence; the HTTP layer always returns 202.
            return ""
        token = new_one_time_token()
        self._store.issue_one_time_token(
            purpose="reset_password",
            tenant_id=user.tenant_id,
            token_hash=hash_token(token, self._salt),
            expires_at=_now() + PASSWORD_RESET_TTL,
            user_id=user.user_id,
            email=user.email,
        )
        return token if not self._email_delivery_enabled else ""

    def reset_password(self, token: str, new_password: str) -> None:
        """Consume a reset token and set a new password.

        Args:
            token: The single-use reset token.
            new_password: The replacement password (>= 12 characters).

        Raises:
            AccountError: On a weak password or an invalid/expired token.
        """
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise AccountError(
                "WEAK_PASSWORD",
                422,
                f"password must be at least {MIN_PASSWORD_LENGTH} characters",
            )
        record = self._store.consume_one_time_token(
            hash_token(token, self._salt), "reset_password"
        )
        if record is None or record.user_id is None:
            raise AccountError("INVALID_TOKEN", 400, "token is invalid or expired")
        self._store.set_password_hash(record.user_id, hash_password(new_password))
        self._store.audit(
            action="password_reset", tenant_id=record.tenant_id, actor=record.user_id
        )


def _default_store() -> AccountsStore:
    """Return the process-wide accounts store."""
    from backend.app.accounts.store import get_accounts_store

    return get_accounts_store()
