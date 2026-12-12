"""Credential primitives: Argon2id passwords, JWTs, rotating refresh tokens.

Rationale (ADR-0007):
    * Argon2id is the OWASP first choice for new systems and resists GPU cracking
      far better than bcrypt at the same memory budget.
    * Access tokens are short-lived HS256 JWTs so ``/v1/route`` stays stateless --
      the latency gate (p95 <= 800 ms) cannot afford a session lookup per call.
    * Refresh tokens are opaque, stored only as an HMAC digest, rotated on every
      use, and grouped into a *family*. Presenting an already-rotated token means
      it leaked, so the whole family is revoked (reuse detection).

No secret is ever logged; the helpers here never interpolate a token or a
password into an exception message.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import os
import secrets
import uuid
from dataclasses import dataclass

import jwt

__all__ = [
    "ACCESS_TOKEN_TTL",
    "REFRESH_TOKEN_TTL",
    "TokenPair",
    "decode_access_token",
    "hash_password",
    "hash_token",
    "mint_access_token",
    "new_refresh_token",
    "verify_password",
]

ACCESS_TOKEN_TTL = _dt.timedelta(minutes=15)
REFRESH_TOKEN_TTL = _dt.timedelta(days=30)
LOCKOUT_THRESHOLD = 5
LOCKOUT_WINDOW = _dt.timedelta(minutes=15)

_ACCESS_TOKEN_TYPE = "access"  # noqa: S105 - token type label, not a secret  # nosec B105
_ARGON2_TIME_COST = 3
_ARGON2_MEMORY_KIB = 65536
_ARGON2_PARALLELISM = 4


@dataclass(frozen=True)
class TokenPair:
    """An issued credential pair.

    Attributes:
        access_token: Short-lived JWT bearer token.
        refresh_token: Opaque rotating refresh token (shown once).
        expires_in: Access-token lifetime in seconds.
        refresh_expires_at: Absolute expiry of the refresh token (UTC).
    """

    access_token: str
    refresh_token: str
    expires_in: int
    refresh_expires_at: _dt.datetime


def hash_password(password: str) -> str:
    """Hash a password with Argon2id.

    Args:
        password: The plaintext password (never stored or logged).

    Returns:
        The encoded Argon2id hash, safe to persist.
    """
    from argon2 import PasswordHasher
    from argon2.exceptions import HashingError

    hasher = PasswordHasher(
        time_cost=_ARGON2_TIME_COST,
        memory_cost=_ARGON2_MEMORY_KIB,
        parallelism=_ARGON2_PARALLELISM,
        hash_len=32,
    )
    try:
        return hasher.hash(password)
    except HashingError as exc:  # pragma: no cover - depends on host entropy
        raise ValueError("password could not be hashed") from exc


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a password against its stored Argon2id hash in constant time.

    Args:
        password: Candidate plaintext password.
        stored_hash: The persisted Argon2id hash.

    Returns:
        True when the password matches.
    """
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerificationError

    hasher = PasswordHasher()
    try:
        return bool(hasher.verify(stored_hash, password))
    except (VerificationError, InvalidHashError):
        return False


def needs_rehash(stored_hash: str) -> bool:
    """Return True when ``stored_hash`` was produced with weaker parameters.

    Args:
        stored_hash: The persisted Argon2id hash.

    Returns:
        True when the hash should be upgraded on next successful login.
    """
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError

    try:
        return bool(PasswordHasher().check_needs_rehash(stored_hash))
    except InvalidHashError:
        return True


def hash_token(token: str, salt: str) -> str:
    """Hash an opaque token (refresh / verification / reset) for storage.

    A keyed hash is used so a database leak alone cannot be turned into a valid
    token even if the token space were guessable.

    Args:
        token: The raw token string.
        salt: The deployment secret (``API_KEY_SALT``).

    Returns:
        A hex HMAC-SHA-256 digest.
    """
    return hmac.new(salt.encode("utf-8"), token.encode("utf-8"), hashlib.sha256).hexdigest()


def new_refresh_token() -> str:
    """Return a new 256-bit URL-safe refresh token."""
    return secrets.token_urlsafe(32)


def new_one_time_token() -> str:
    """Return a new 256-bit URL-safe single-use token."""
    return secrets.token_urlsafe(32)


def mint_access_token(
    *,
    tenant_id: str,
    user_id: str,
    role: str,
    secret: str,
    issuer: str | None,
    audience: str | None,
    now: _dt.datetime | None = None,
    ttl: _dt.timedelta = ACCESS_TOKEN_TTL,
) -> str:
    """Mint a short-lived HS256 access token.

    Args:
        tenant_id: Owning tenant (the IDOR filter key the API trusts).
        user_id: The authenticated user.
        role: ``owner`` | ``admin`` | ``member``.
        secret: JWT signing secret.
        issuer: ``iss`` claim.
        audience: ``aud`` claim.
        now: Override for tests.
        ttl: Token lifetime.

    Returns:
        The encoded JWT.
    """
    issued_at = now or _dt.datetime.now(_dt.UTC)
    payload: dict[str, object] = {
        "sub": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "typ": _ACCESS_TOKEN_TYPE,
        "iat": int(issued_at.timestamp()),
        "exp": int((issued_at + ttl).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    if issuer:
        payload["iss"] = issuer
    if audience:
        payload["aud"] = audience
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_access_token(
    token: str,
    *,
    secret: str,
    issuer: str | None,
    audience: str | None,
) -> dict[str, object]:
    """Decode and validate an access token.

    Args:
        token: The bearer token.
        secret: JWT signing secret.
        issuer: Expected ``iss`` (skipped when None).
        audience: Expected ``aud`` (skipped when None).

    Returns:
        The validated claims.

    Raises:
        ValueError: When the token is expired, malformed, or of the wrong type.
    """
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            audience=audience,
            issuer=issuer,
            options={
                "require": ["exp", "sub", "tenant_id"],
                "verify_aud": audience is not None,
                "verify_iss": issuer is not None,
            },
        )
    except jwt.PyJWTError as exc:
        raise ValueError("invalid access token") from exc
    if claims.get("typ") != _ACCESS_TOKEN_TYPE:
        raise ValueError("not an access token")
    return dict(claims)


def slugify(value: str) -> str:
    """Return a URL-safe slug for an organization name.

    Args:
        value: Free-form name.

    Returns:
        Lowercase slug with single dashes, max 48 characters.
    """
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in value.lower())
    parts = [part for part in cleaned.split("-") if part]
    return "-".join(parts)[:48] or "org"


def api_key_prefix() -> str:
    """Return a short, non-secret prefix that identifies an API key at a glance.

    Returns:
        An 8-character lowercase hex string, stored in cleartext next to the hash
        so a user can tell their keys apart in the UI.
    """
    return base64.b32encode(os.urandom(5)).decode("ascii").lower()[:8]
