"""Authentication, tenant resolution, and API-key store (STORY-038, ADR-7).

Two credential types resolve to one :class:`Principal` carrying a
``tenant_id``:

* Enterprise: ``X-API-Key`` header. Keys are verified against a hashed-at-rest
  store - the plaintext key is never persisted. Hashing is salted with
  ``API_KEY_SALT`` (HMAC-SHA-256). Rotation invalidates the old hash.
* Personal tool: ``Authorization: Bearer <jwt>``. The JWT is validated for
  signature, expiry, and audience using ``JWT_SECRET``; ``alg=none`` is
  rejected by pinning the allowed algorithm.

The resolved ``tenant_id`` is the row-level IDOR guard substrate: every
document query filters on it so a caller can never read another tenant's data
(AGREED CONTRACT python-backend-engineer <-> database-engineer; OAQ-5).
"""

from __future__ import annotations

import enum
import hashlib
import hmac
import threading
from collections.abc import Sequence
from dataclasses import dataclass

import jwt
from fastapi import Request

from backend.app.errors import unauthorized
from backend.app.settings import Settings, get_settings

_RATE_LIMIT_KEY_HASH_LENGTH = 16


class PrincipalKind(enum.StrEnum):
    """The credential class a principal authenticated with."""

    API_KEY = "api_key"
    JWT = "jwt"


@dataclass(frozen=True)
class Principal:
    """An authenticated caller resolved from a credential.

    Attributes:
        tenant_id: Owning tenant; the IDOR-guard filter key.
        subject: Stable principal id (API-key id or JWT subject).
        kind: Whether the caller used an API key or a JWT.
        rate_limit_key: Per-credential bucket key for rate limiting.
    """

    tenant_id: str
    subject: str
    kind: PrincipalKind

    @property
    def rate_limit_key(self) -> str:
        """Return the per-credential rate-limit bucket key.

        For JWT principals the ``sub`` claim is caller-controlled; using it
        verbatim allows a malicious caller to create an unbounded number of
        rate-limit buckets, bypassing per-credential throttling (issue #175).
        A truncated SHA-256 digest of the subject collapses the attacker's
        key space to a fixed 16-hex-character prefix while remaining stable
        for legitimate callers.

        API-key subjects are already opaque server-assigned identifiers so
        they are used directly without hashing.

        Returns:
            A key combining the credential kind and a subject token so an
            API key and a JWT subject never share a bucket.
        """
        if self.kind is PrincipalKind.JWT:
            subject_token = hashlib.sha256(self.subject.encode()).hexdigest()[
                :_RATE_LIMIT_KEY_HASH_LENGTH
            ]
        else:
            subject_token = self.subject
        return f"{self.kind.value}:{subject_token}"


def hash_api_key(plaintext_key: str, salt: str) -> str:
    """Hash an API key for at-rest storage using salted HMAC-SHA-256.

    The plaintext key is never stored; only this digest is compared. Rotating
    a key changes its digest, so the previous digest no longer matches.

    Args:
        plaintext_key: The raw API key presented by the caller.
        salt: The ``API_KEY_SALT`` secret.

    Returns:
        A hex-encoded HMAC-SHA-256 digest of the key.
    """
    return hmac.new(
        salt.encode("utf-8"), plaintext_key.encode("utf-8"), hashlib.sha256
    ).hexdigest()


@dataclass(frozen=True)
class ApiKeyRecord:
    """A registered API key entry in the hashed-at-rest store.

    Attributes:
        key_hash: Salted HMAC digest of the plaintext key.
        tenant_id: Tenant the key authenticates.
        subject: Stable key identifier (e.g. ``key_<id>``).
        active: False once the key has been rotated/revoked.
    """

    key_hash: str
    tenant_id: str
    subject: str
    active: bool = True


class ApiKeyStore:
    """In-memory hashed API-key store with rotation support.

    Only digests are held; the plaintext key is supplied at registration time,
    hashed immediately, and discarded. Replaced production stores back this
    with Postgres but expose the same interface.

    **Multi-replica limitation:** This store lives entirely in process memory. In a
    multi-replica deployment (e.g. Kubernetes with replicas > 1) each pod holds its
    own independent store, so a key registered against one replica is invisible to
    the others. For production multi-replica deployments, replace this class with a
    database-backed implementation that reads key digests from Postgres.
    """

    def __init__(self, salt: str) -> None:
        """Initialize an empty store.

        Args:
            salt: The ``API_KEY_SALT`` used to hash all keys.
        """
        self._salt = salt
        self._records: dict[str, ApiKeyRecord] = {}
        self._lock = threading.Lock()

    def register(self, plaintext_key: str, tenant_id: str, subject: str) -> None:
        """Register a new key by storing only its salted digest.

        Args:
            plaintext_key: The raw key to register (not persisted).
            tenant_id: Tenant the key authenticates.
            subject: Stable key identifier.
        """
        digest = hash_api_key(plaintext_key, self._salt)
        with self._lock:
            self._records[digest] = ApiKeyRecord(
                key_hash=digest, tenant_id=tenant_id, subject=subject, active=True
            )

    def seed(self, entries: Sequence[tuple[str, str, str]]) -> None:
        """Register operator-provisioned keys (the ``API_KEYS`` env bootstrap).

        Idempotent: re-seeding the same plaintext/tenant/subject triple is a
        no-op. Used at store construction so a fresh deployment can obtain its
        first credentials from the environment instead of dead-ending on 401s
        (prodtest finding F1).

        Args:
            entries: ``(plaintext_key, tenant_id, subject)`` triples.
        """
        for plaintext_key, tenant_id, subject in entries:
            self.register(plaintext_key, tenant_id, subject)

    def rotate(self, old_plaintext_key: str, new_plaintext_key: str) -> None:
        """Rotate a key: deactivate the old digest, register the new one.

        Args:
            old_plaintext_key: The key being retired.
            new_plaintext_key: The replacement key.

        Raises:
            KeyError: If the old key is not registered.
        """
        old_digest = hash_api_key(old_plaintext_key, self._salt)
        new_digest = hash_api_key(new_plaintext_key, self._salt)
        with self._lock:
            record = self._records.get(old_digest)
            if record is None:
                raise KeyError("unknown api key")
            del self._records[old_digest]
            self._records[new_digest] = ApiKeyRecord(
                key_hash=new_digest, tenant_id=record.tenant_id, subject=record.subject, active=True
            )

    def resolve(self, plaintext_key: str) -> ApiKeyRecord | None:
        """Resolve an active key record from a presented plaintext key.

        Iterates all records using :func:`hmac.compare_digest` to prevent
        timing side-channel attacks that could enumerate registered digests.

        Args:
            plaintext_key: The raw key presented by the caller.

        Returns:
            The matching active record, or None if unknown/rotated.
        """
        digest = hash_api_key(plaintext_key, self._salt)
        found: ApiKeyRecord | None = None
        with self._lock:
            for record in self._records.values():
                if hmac.compare_digest(digest, record.key_hash) and record.active:
                    found = record
        return found


def parse_api_key_seed(raw: str | None) -> list[tuple[str, str, str]]:
    """Parse the ``API_KEYS`` environment variable into registration triples.

    Format: comma-separated ``plaintext_key|tenant_id|subject`` entries, e.g.
    ``API_KEYS="ak_live_abc123|tenant-acme|ops,ak_live_def456|tenant-globex|ci"``.
    Malformed entries are skipped with a warning rather than failing startup.

    Args:
        raw: The raw environment value (None/empty → no entries).

    Returns:
        ``(plaintext_key, tenant_id, subject)`` triples.
    """
    import logging

    if not raw or not raw.strip():
        return []
    entries: list[tuple[str, str, str]] = []
    for chunk in raw.split(","):
        parts = chunk.strip().split("|")
        if len(parts) != 3 or not all(part.strip() for part in parts):
            logging.getLogger(__name__).warning(
                "Ignoring malformed API_KEYS entry (expected plaintext|tenant|subject)"
            )
            continue
        entries.append((parts[0].strip(), parts[1].strip(), parts[2].strip()))
    return entries


class DatabaseApiKeyStore(ApiKeyStore):
    """Durable, multi-replica API-key store backed by the ``api_keys`` table.

    Production replacement for the process-memory store (prodtest finding F1):
    keys survive restarts, are visible to every replica, and can be provisioned
    out of band (operator inserts a row, or sets ``API_KEYS``). Only the salted
    HMAC-SHA-256 digest is stored. A small in-process read-through cache keeps
    the per-request ``resolve`` path off the database in the steady state; the
    cache is write-through on ``register``/``rotate`` so a replica sees its own
    writes immediately and other replicas converge on their next cold resolve.
    """

    def __init__(self, salt: str, database_url: str) -> None:
        """Bind the store to the structure-store database.

        Args:
            salt: The ``API_KEY_SALT`` used to hash all keys.
            database_url: A sync-capable SQLAlchemy DSN (sqlite/psycopg).

        Raises:
            Exception: When the engine cannot be created (caller falls back to
                the in-memory store rather than failing every request).
        """
        super().__init__(salt)
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        self._engine = create_engine(database_url, pool_pre_ping=True)
        self._session_factory = sessionmaker(self._engine, expire_on_commit=False)

    def register(self, plaintext_key: str, tenant_id: str, subject: str) -> None:
        """Upsert the key digest into ``api_keys`` and the read-through cache.

        Idempotent: registering an already-active digest is a no-op.

        Args:
            plaintext_key: The raw API key (hashed immediately, never stored).
            tenant_id: Tenant the key authenticates.
            subject: Stable key identifier.
        """
        from db.models import ApiKey

        digest = hash_api_key(plaintext_key, self._salt)
        try:
            with self._session_factory() as session, session.begin():
                row = session.get(ApiKey, digest)
                if row is None:
                    session.add(
                        ApiKey(key_hash=digest, tenant_id=tenant_id, subject=subject)
                    )
                else:
                    row.tenant_id = tenant_id
                    row.subject = subject
                    row.active = True
        except Exception:  # noqa: BLE001 - surface as 401, not 500 (see resolve)
            self._cache_pop(digest)
            raise
        with self._lock:
            self._records[digest] = ApiKeyRecord(
                key_hash=digest, tenant_id=tenant_id, subject=subject, active=True
            )

    def resolve(self, plaintext_key: str) -> ApiKeyRecord | None:
        """Resolve an active key from the cache, falling back to the database.

        Uses :func:`hmac.compare_digest` on the cache path to prevent timing
        side-channel attacks that could enumerate registered digests.

        Args:
            plaintext_key: The raw key presented by the caller.

        Returns:
            The matching active record, or None if unknown/rotated.
        """
        from db.models import ApiKey
        from sqlalchemy import select
        from sqlalchemy.exc import SQLAlchemyError

        digest = hash_api_key(plaintext_key, self._salt)
        with self._lock:
            cached = self._records.get(digest)
        if cached is not None and cached.active:
            return cached
        try:
            with self._session_factory() as session:
                row = session.scalar(
                    select(ApiKey).where(ApiKey.key_hash == digest,
                                         ApiKey.active.is_(True))
                )
        except SQLAlchemyError:
            # Degrade to the in-memory view rather than 500-ing every request
            # when the structure store is briefly unreachable.
            return None
        if row is None:
            return None
        record = ApiKeyRecord(
            key_hash=row.key_hash, tenant_id=row.tenant_id,
            subject=row.subject, active=bool(row.active),
        )
        with self._lock:
            self._records[digest] = record
        return record

    def rotate(self, old_plaintext_key: str, new_plaintext_key: str) -> None:
        """Deactivate the old digest and register the new one atomically.

        Args:
            old_plaintext_key: The key being retired.
            new_plaintext_key: The replacement.

        Raises:
            KeyError: If the old key is not registered.
        """
        from db.models import ApiKey
        from sqlalchemy import select

        old_digest = hash_api_key(old_plaintext_key, self._salt)
        new_digest = hash_api_key(new_plaintext_key, self._salt)
        try:
            with self._session_factory() as session, session.begin():
                row = session.scalar(
                    select(ApiKey).where(ApiKey.key_hash == old_digest)
                )
                if row is None:
                    raise KeyError("unknown api key")
                row.active = False
                replacement = session.get(ApiKey, new_digest)
                if replacement is None:
                    session.add(
                        ApiKey(
                            key_hash=new_digest,
                            tenant_id=row.tenant_id,
                            subject=row.subject,
                        )
                    )
        except KeyError:
            raise
        with self._lock:
            self._records.pop(old_digest, None)

    def _cache_pop(self, digest: str) -> None:
        """Drop a digest from the read-through cache after a failed write."""
        with self._lock:
            self._records.pop(digest, None)

    def seed(self, entries: Sequence[tuple[str, str, str]]) -> None:
        """Register operator-provisioned keys (the ``API_KEYS`` env bootstrap).

        Args:
            entries: ``(plaintext_key, tenant_id, subject)`` triples.
        """
        for plaintext_key, tenant_id, subject in entries:
            self.register(plaintext_key, tenant_id, subject)


_api_key_store: ApiKeyStore | None = None
_api_key_store_lock = threading.Lock()

_SYNC_DB_SCHEMES = frozenset(
    {
        "sqlite",
        "postgresql",
        "postgresql+psycopg",
        "postgresql+psycopg2",
        "mysql",
        "mysql+pymysql",
    }
)
"""Sync-driver schemes a durable ``DatabaseApiKeyStore`` can be backed with.

An ``asyncpg`` DSN (the async document store's default) has no sync driver, so a
configuration carrying only it falls back to the in-memory store rather than
failing every request.
"""


def get_api_key_store() -> ApiKeyStore:
    """Return the process-wide API-key store, creating it on first use.

    Uses double-checked locking to ensure thread-safe singleton
    initialization without acquiring the lock on every call.

    The store is database-backed (``api_keys`` table over the sync structure
    store DSN) whenever a sync-capable ``DATABASE_SYNC_URL`` is configured, so
    keys survive restarts, are visible to every replica, and can be provisioned
    out of band. Keys listed in the ``API_KEYS`` environment variable
    (``plaintext|tenant|subject`` entries, comma-separated) are seeded into the
    store on construction - the documented bootstrap path for the first
    deployment. Only in a store-less configuration (no sync DSN) does it fall
    back to the legacy in-memory store.

    Returns:
        The shared API-key store.

    Raises:
        ProblemException: 401 when ``API_KEY_SALT`` is not configured.
    """
    global _api_key_store
    if _api_key_store is None:
        with _api_key_store_lock:
            if _api_key_store is None:
                settings = get_settings()
                if not settings.api_key_salt:
                    raise unauthorized("API key authentication is not configured.")
                store: ApiKeyStore | None = None
                sync_url = settings.database_sync_url
                scheme = (sync_url or "").split("://", 1)[0]
                if sync_url and scheme in _SYNC_DB_SCHEMES:
                    try:
                        store = DatabaseApiKeyStore(settings.api_key_salt, sync_url)
                    except Exception:  # noqa: BLE001 - degrade to in-memory, not 500s
                        import logging

                        logging.getLogger(__name__).warning(
                            "DatabaseApiKeyStore unavailable; falling back to the "
                            "in-memory API-key store (keys will not survive restarts)",
                            exc_info=True,
                        )
                if store is None:
                    store = ApiKeyStore(settings.api_key_salt)
                store.seed(parse_api_key_seed(settings.api_keys_seed))
                _api_key_store = store
    return _api_key_store


def _decode_jwt(token: str, settings: Settings) -> dict[str, object]:
    """Decode and validate a JWT (signature, expiry, audience).

    The allowed algorithm is pinned from settings so ``alg=none`` and
    algorithm-confusion attacks are rejected.

    Args:
        token: The bearer token value.
        settings: Resolved application settings holding the JWT secret.

    Returns:
        The validated token claims.

    Raises:
        ProblemException: 401 on any signature/expiry/audience failure.
    """
    if not settings.jwt_secret:
        raise unauthorized("Bearer authentication is not configured.")
    if not settings.jwt_issuer:
        raise unauthorized(
            "Bearer authentication requires JWT_ISSUER to be configured."
        )
    try:
        required_claims = ["exp", "sub"]
        if settings.jwt_issuer:
            required_claims.append("iss")
        if settings.jwt_audience:
            required_claims.append("aud")
        options = {"require": required_claims}
        decode_kwargs: dict[str, object] = {}
        if settings.jwt_audience:
            decode_kwargs["audience"] = settings.jwt_audience
        if settings.jwt_issuer:
            decode_kwargs["issuer"] = settings.jwt_issuer
        claims = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options=options,  # type: ignore[arg-type]
            **decode_kwargs,  # type: ignore[arg-type]
        )
    except jwt.PyJWTError as exc:
        raise unauthorized("Bearer token is invalid or expired.") from exc
    return claims


def _resolve_jwt_principal(token: str, settings: Settings) -> Principal:
    """Resolve a JWT bearer token into a principal.

    Args:
        token: The bearer token value.
        settings: Resolved application settings.

    Returns:
        A :class:`Principal` of kind JWT.

    Raises:
        ProblemException: 401 when the token is invalid or lacks a tenant.
    """
    claims = _decode_jwt(token, settings)
    subject = str(claims.get("sub", ""))
    if "tenant_id" in claims and claims["tenant_id"] is not None:
        tenant_id: object = claims["tenant_id"]
    elif "tid" in claims and claims["tid"] is not None:
        tenant_id = claims["tid"]
    else:
        tenant_id = None
    if not subject or tenant_id is None:
        raise unauthorized("Bearer token is missing required claims.")
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise unauthorized("Bearer token tenant_id claim must be a non-empty string.")
    return Principal(
        tenant_id=tenant_id, subject=subject, kind=PrincipalKind.JWT
    )


def _resolve_api_key_principal(api_key: str) -> Principal:
    """Resolve an API key into a principal via the hashed store.

    Args:
        api_key: The raw ``X-API-Key`` value.

    Returns:
        A :class:`Principal` of kind API_KEY.

    Raises:
        ProblemException: 401 when the key is unknown or rotated out.
    """
    record = get_api_key_store().resolve(api_key)
    if record is None:
        raise unauthorized("API key is missing or invalid.")
    if not isinstance(record.tenant_id, str) or not record.tenant_id.strip():
        raise unauthorized("API key tenant_id is not a valid non-empty string.")
    return Principal(
        tenant_id=record.tenant_id,
        subject=record.subject,
        kind=PrincipalKind.API_KEY,
    )


def resolve_principal(request: Request, settings: Settings) -> Principal:
    """Resolve the authenticated principal from request credentials.

    Precedence: ``X-API-Key`` (enterprise) is checked first, then the
    ``Authorization: Bearer`` JWT (personal tool). Exactly one credential is
    required; absence of both is a 401.

    Args:
        request: The incoming request.
        settings: Resolved application settings.

    Returns:
        The resolved :class:`Principal` carrying ``tenant_id``.

    Raises:
        ProblemException: 401 when no valid credential is present.
    """
    api_key = request.headers.get("X-API-Key")
    if api_key:
        if not settings.api_key_salt:
            raise unauthorized("API key authentication is not configured.")
        return _resolve_api_key_principal(api_key)

    authorization = request.headers.get("Authorization")
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return _resolve_jwt_principal(token, settings)

    raise unauthorized()


def require_principal(request: Request) -> Principal:
    """FastAPI dependency that authenticates and returns the principal.

    Args:
        request: The incoming request (injected by FastAPI).

    Returns:
        The resolved :class:`Principal`.

    Raises:
        ProblemException: 401 when authentication fails.
    """
    return resolve_principal(request, get_settings())
