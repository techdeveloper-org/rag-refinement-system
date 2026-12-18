"""Self-serve account, API-key, organization, usage and plan endpoints (ADR-0007).

Every route is additive under ``/v1`` and returns RFC 7807 problems. The JWT bearer
is used only for account operations; the data-plane endpoints keep accepting
``X-API-Key`` (or a JWT) exactly as before.

Tenant isolation (rule R8): every handler derives ``tenant_id`` from the verified
token and passes it to every store call. There is no route that accepts a tenant id
from the request body.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from backend.app.accounts.service import AccountError, AccountService
from backend.app.errors import ProblemException, service_unavailable, unauthorized
from backend.app.metering.quota import QuotaService, get_quota_service
from backend.app.security.rate_limit import RateLimiter, get_rate_limiter  # noqa: F401

__all__ = ["router", "get_account_service"]

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["accounts"])

_AUTH_WINDOW_LIMIT = 20
"""Authentication attempts allowed per minute per client IP (brute-force guard)."""


class ProblemDetail(BaseModel):
    """RFC 7807 problem document (documented on every error response)."""

    type: str
    title: str
    status: int
    code: str
    detail: str | None = None


class SignupRequest(BaseModel):
    """Signup payload."""

    email: EmailStr
    password: str = Field(min_length=12, max_length=256)
    organization_name: str | None = Field(default=None, max_length=120)
    display_name: str | None = Field(default=None, max_length=120)
    plan_id: str = Field(default="free", max_length=40)
    country: str | None = Field(default=None, min_length=2, max_length=2)


class SignupResponse(BaseModel):
    """Signup result. ``verification_token`` is only returned when email delivery
    is disabled (local/dev); in production the token is emailed."""

    tenant_id: str
    user_id: str
    email: str
    verification_token: str | None = None
    next_step: str = "verify_email"


class VerifyEmailRequest(BaseModel):
    """Email verification payload."""

    token: str = Field(min_length=8, max_length=512)


class LoginRequest(BaseModel):
    """Login payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TokenResponse(BaseModel):
    """Issued credential pair."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"  # noqa: S105 - a scheme name, not a credential
    expires_in: int


class RefreshRequest(BaseModel):
    """Refresh payload."""

    refresh_token: str = Field(min_length=8, max_length=512)


class PasswordResetRequest(BaseModel):
    """Password reset request payload."""

    email: EmailStr


class PasswordResetConfirm(BaseModel):
    """Password reset confirmation payload."""

    token: str = Field(min_length=8, max_length=512)
    new_password: str = Field(min_length=12, max_length=256)


class MeResponse(BaseModel):
    """The authenticated principal and its organization."""

    user_id: str
    tenant_id: str
    email: str
    role: str
    email_verified: bool
    organization: dict[str, Any]


class ApiKeyCreateRequest(BaseModel):
    """API key creation payload."""

    name: str = Field(min_length=1, max_length=80)
    scopes: list[str] | None = None


class ApiKeyResponse(BaseModel):
    """API key metadata (the plaintext is only present on creation)."""

    key_id: str
    name: str | None
    prefix: str | None
    scopes: list[str]
    active: bool
    created_at: str
    last_used_at: str | None
    revoked_at: str | None


class ApiKeyCreateResponse(BaseModel):
    """API key creation result: plaintext is shown exactly once."""

    api_key: str
    key: ApiKeyResponse
    warning: str = "Store this key now: it cannot be shown again."


class MemberResponse(BaseModel):
    """A tenant member."""

    user_id: str
    email: str
    role: str
    created_at: str


class InviteRequest(BaseModel):
    """Member invitation payload."""

    email: EmailStr
    role: str = Field(default="member", pattern="^(admin|member)$")


class RoleChangeRequest(BaseModel):
    """Role change payload."""

    role: str = Field(pattern="^(owner|admin|member)$")


class OrganizationUpdateRequest(BaseModel):
    """Billing/organization details."""

    name: str | None = Field(default=None, max_length=120)
    billing_name: str | None = Field(default=None, max_length=200)
    tax_id: str | None = Field(default=None, max_length=40)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    billing_address: dict[str, Any] | None = None


class UsageResponse(BaseModel):
    """Usage and plan for the current period."""

    plan: dict[str, Any] | None
    period: dict[str, str]
    usage: dict[str, Any]
    cost_micro_usd: int
    documents_used: int


class AccountExport(BaseModel):
    """Whole-account data export (DPDP right to access / GDPR portability).

    Every section is the caller's own tenant-scoped data. Document TEXT is not
    embedded here (an account can hold hundreds of pages); the per-document
    export ``GET /v1/documents/{doc_id}/data`` carries the full derived content,
    and this export carries the inventory that locates it.
    """

    generated_at: str
    tenant_id: str
    organization: dict[str, Any]
    profile: dict[str, Any]
    members: list[dict[str, Any]]
    api_keys: list[dict[str, Any]]
    usage: dict[str, Any]
    subscription: dict[str, Any] | None = None
    invoices: list[dict[str, Any]]
    documents: list[dict[str, Any]]
    documents_total_count: int
    notes: list[str] = Field(default_factory=list)


class PlanResponse(BaseModel):
    """A plan's customer-visible shape."""

    id: str
    name: str
    audience: str
    price_minor: int
    currency: str
    billing_interval: str
    included_documents: int | None
    included_routing_calls: int | None
    included_answer_queries: int | None
    included_storage_mb: int | None
    overage_routing_call_micro_usd: int
    features: dict[str, Any]


def get_account_service() -> AccountService:
    """Return the process-wide account service.

    Returns:
        A configured :class:`AccountService`.
    """
    return AccountService.from_settings()


def _client_ip(request: Request) -> str:
    """Return the best-effort client IP used for the auth rate limit bucket.

    Args:
        request: Incoming request.

    Returns:
        The client address (``"unknown"`` when unavailable).
    """
    return request.client.host if request.client else "unknown"


def _guard_auth(request: Request, bucket: str) -> None:
    """Apply the per-IP brute-force rate limit to an auth endpoint.

    Args:
        request: Incoming request.
        bucket: Endpoint name for the rate-limit key.

    Raises:
        ProblemException: 429 when the bucket is exhausted.
    """
    limiter = get_rate_limiter()
    key = f"auth:{bucket}:{_client_ip(request)}"
    # ``check`` raises the RFC 7807 429 itself, with Retry-After.
    limiter.check(key, limit=_AUTH_WINDOW_LIMIT)


def _to_problem(exc: AccountError) -> ProblemException:
    """Translate an :class:`AccountError` into an RFC 7807 problem.

    Args:
        exc: The account error.

    Returns:
        A configured problem exception.
    """
    titles = {
        400: "Bad Request",
        401: "Unauthorized",
        403: "Forbidden",
        404: "Not Found",
        409: "Conflict",
        422: "Unprocessable Entity",
        423: "Locked",
    }
    return ProblemException(
        status_code=exc.status,
        code=exc.code,
        title=titles.get(exc.status, "Error"),
        detail=exc.detail,
    )


def current_claims(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """Resolve and validate the JWT bearer for account endpoints.

    Args:
        request: Incoming request (used for the dependency cache).
        authorization: The ``Authorization`` header.

    Returns:
        The decoded claims.

    Raises:
        ProblemException: 401 when the header is missing or the token invalid.
    """
    if not authorization or not authorization.lower().startswith("bearer "):
        raise unauthorized("A Bearer token is required for this endpoint.")
    token = authorization.split(" ", 1)[1].strip()
    service = get_account_service()
    try:
        return service.principal_from_token(token)
    except AccountError as exc:
        raise _to_problem(exc) from exc


Claims = Annotated[dict[str, Any], Depends(current_claims)]


def _require_role(claims: dict[str, Any], *allowed: str) -> None:
    """Raise 403 unless the caller's role is in ``allowed``.

    Args:
        claims: The decoded JWT claims.
        allowed: Roles permitted to perform the action.

    Raises:
        ProblemException: 403 when the role is not permitted.
    """
    role = str(claims.get("role", "member"))
    if role not in allowed:
        raise ProblemException(
            status_code=status.HTTP_403_FORBIDDEN,
            code="FORBIDDEN",
            title="Forbidden",
            detail=f"this action requires one of: {', '.join(allowed)}",
        )


# --------------------------------------------------------------------- signup
@router.post(
    "/auth/signup",
    response_model=SignupResponse,
    status_code=status.HTTP_201_CREATED,
    responses={409: {"model": ProblemDetail}, 422: {"model": ProblemDetail}},
    summary="Create an organization and its owner account",
)
def signup(body: SignupRequest, request: Request) -> SignupResponse:
    """Create an organization, owner user and email-verification token.

    Args:
        body: Signup payload.
        request: Incoming request (rate limiting).

    Returns:
        The created ids and (in non-email mode) the verification token.
    """
    _guard_auth(request, "signup")
    service = get_account_service()
    try:
        result = service.signup(
            email=str(body.email),
            password=body.password,
            organization_name=body.organization_name,
            display_name=body.display_name,
            plan_id=body.plan_id,
            country=body.country,
        )
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return SignupResponse(
        tenant_id=result.tenant_id,
        user_id=result.user_id,
        email=result.email,
        verification_token=result.verification_token or None,
    )


@router.post(
    "/auth/verify-email",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={400: {"model": ProblemDetail}},
    summary="Consume an email-verification token",
)
def verify_email(body: VerifyEmailRequest, request: Request) -> Response:
    """Verify an email address with a single-use token.

    Args:
        body: The token payload.
        request: Incoming request (rate limiting).

    Returns:
        An empty 204 response.
    """
    _guard_auth(request, "verify")
    try:
        get_account_service().verify_email(body.token)
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------- login
@router.post(
    "/auth/login",
    response_model=TokenResponse,
    responses={401: {"model": ProblemDetail}, 423: {"model": ProblemDetail}},
    summary="Exchange email+password for an access and refresh token",
)
def login(body: LoginRequest, request: Request) -> TokenResponse:
    """Authenticate a user.

    Args:
        body: Credentials.
        request: Incoming request (rate limiting; user agent recorded).

    Returns:
        A token pair.
    """
    _guard_auth(request, "login")
    service = get_account_service()
    try:
        tokens, _user_id, _tenant_id = service.login(
            email=str(body.email),
            password=body.password,
            user_agent=request.headers.get("user-agent"),
        )
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/auth/refresh",
    response_model=TokenResponse,
    responses={401: {"model": ProblemDetail}},
    summary="Rotate a refresh token",
)
def refresh(body: RefreshRequest, request: Request) -> TokenResponse:
    """Rotate a refresh token (reuse revokes the whole family).

    Args:
        body: The refresh token.
        request: Incoming request (user agent recorded).

    Returns:
        A fresh token pair.
    """
    _guard_auth(request, "refresh")
    service = get_account_service()
    try:
        tokens = service.refresh(
            body.refresh_token, user_agent=request.headers.get("user-agent")
        )
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
    )


@router.post(
    "/auth/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke a refresh-token family",
)
def logout(body: RefreshRequest) -> Response:
    """Revoke the refresh-token family of the presented token.

    Args:
        body: The refresh token to revoke.

    Returns:
        An empty 204 response (idempotent: an unknown token is also 204).
    """
    get_account_service().logout(body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/auth/password-reset",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a password reset",
)
def request_password_reset(
    body: PasswordResetRequest, request: Request
) -> dict[str, Any]:
    """Start a password reset. Always 202 so account existence is not revealed.

    Args:
        body: The account email.
        request: Incoming request (rate limiting).

    Returns:
        ``{"status": "accepted"}`` plus the token in non-email mode.
    """
    _guard_auth(request, "reset")
    token = get_account_service().request_password_reset(str(body.email))
    payload: dict[str, Any] = {"status": "accepted"}
    if token:
        payload["reset_token"] = token
        payload["note"] = (
            "email delivery is disabled; use this token with "
            "/v1/auth/password-reset/confirm"
        )
    return payload


@router.post(
    "/auth/password-reset/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Complete a password reset",
)
def confirm_password_reset(body: PasswordResetConfirm, request: Request) -> Response:
    """Consume a reset token and set a new password.

    Args:
        body: Token plus new password.
        request: Incoming request (rate limiting).

    Returns:
        An empty 204 response.
    """
    _guard_auth(request, "reset_confirm")
    try:
        get_account_service().reset_password(body.token, body.new_password)
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ identity
@router.get(
    "/auth/me",
    response_model=MeResponse,
    responses={401: {"model": ProblemDetail}},
    summary="Return the authenticated principal and its organization",
)
def me(claims: Claims) -> MeResponse:
    """Return the caller's identity and organization.

    Args:
        claims: Validated JWT claims.

    Returns:
        The principal view.
    """
    service = get_account_service()
    store = service._store  # noqa: SLF001 - same package, deliberate reuse
    user = store.get_user(str(claims["sub"]))
    organization = store.get_organization(str(claims["tenant_id"]))
    if user is None or organization is None:
        raise unauthorized("the account no longer exists")
    return MeResponse(
        user_id=user.user_id,
        tenant_id=user.tenant_id,
        email=user.email,
        role=str(claims.get("role", "member")),
        email_verified=user.email_verified_at is not None,
        organization={
            "tenant_id": organization.tenant_id,
            "name": organization.name,
            "slug": organization.slug,
            "plan_id": organization.plan_id,
            "status": organization.status,
            "data_policy": organization.data_policy,
            "residency_region": organization.residency_region,
            "billing_name": organization.billing_name,
            "tax_id": organization.tax_id,
            "country": organization.country,
        },
    )


# --------------------------------------------------------------- data export
def _now_iso() -> str:
    """Current UTC time as ISO-8601 (compliance timestamps are UTC-stamped)."""
    import datetime as _dt

    return _dt.datetime.now(_dt.UTC).isoformat()


def _iso(value: Any) -> str | None:
    """Render an optional datetime as ISO-8601 (None passes through)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return str(value.isoformat())


def _billing_invoices(tenant_id: str) -> list[dict[str, Any]]:
    """Return the tenant's invoices as export rows (billing is best-effort).

    A billing provider being misconfigured must not block a statutory data
    access request, so any failure here yields an empty list instead of a 500.
    """
    try:
        from backend.app.billing.service import get_billing_service

        invoices = get_billing_service().list_invoices(tenant_id)
    except Exception:  # noqa: BLE001 - see docstring: export must not fail on billing
        _log.warning("account export: invoice lookup failed", exc_info=True)
        return []
    return [
        {
            "invoice_id": invoice.invoice_id,
            "number": invoice.number,
            "period_start": _iso(invoice.period_start),
            "period_end": _iso(invoice.period_end),
            "subtotal_minor": invoice.subtotal_minor,
            "tax_minor": invoice.tax_minor,
            "total_minor": invoice.total_minor,
            "currency": invoice.currency,
            "status": invoice.status,
            "line_items": list(invoice.line_items or []),
        }
        for invoice in invoices
    ]


@router.get(
    "/account/export",
    response_model=AccountExport,
    responses={401: {"model": ProblemDetail}, 503: {"model": ProblemDetail}},
    summary="Export the whole account's data (DPDP access / GDPR portability)",
)
async def export_account(
    claims: Claims,
    quota: QuotaService = Depends(get_quota_service),
) -> AccountExport:
    """Export every tenant-scoped record the account holds (HANDOFF item 8.2).

    Assembles organization, profile, members, API-key metadata, the usage
    ledger summary, billing state and the document inventory in one payload so
    a customer can take their data with them ("no lock-in"). Document text is
    intentionally not embedded: use the per-document export for full derived
    content. The access is audited.

    Args:
        claims: Validated JWT claims.
        quota: Quota service (usage + plan + period summary).

    Returns:
        An :class:`AccountExport`.

    Raises:
        ProblemException: 401 when the account no longer exists; 503 when the
            structure store is unreachable (the inventory is a core part of
            the export, so unlike the per-document export this fails closed).
    """
    from backend.app.api.dependencies import get_document_store
    from backend.app.api.interfaces import DependencyUnavailable

    tenant_id = str(claims["tenant_id"])
    service = get_account_service()
    store = service._store  # noqa: SLF001 - same package, deliberate reuse
    user = store.get_user(str(claims["sub"]))
    organization = store.get_organization(tenant_id)
    if user is None or organization is None:
        raise unauthorized("the account no longer exists")

    subscription = store.get_subscription(tenant_id)
    invoices = _billing_invoices(tenant_id)
    keys = store.list_api_keys(tenant_id)
    members = store.list_members(tenant_id)
    try:
        records, total = await get_document_store().list_documents(
            tenant_id, page=1, page_size=200, domain=None
        )
    except DependencyUnavailable as exc:
        raise service_unavailable(
            str(exc) or "Document store unavailable; the export cannot be assembled."
        ) from exc

    payload = AccountExport(
        generated_at=_now_iso(),
        tenant_id=tenant_id,
        organization={
            "tenant_id": organization.tenant_id,
            "name": organization.name,
            "slug": organization.slug,
            "plan_id": organization.plan_id,
            "status": organization.status,
            "data_policy": organization.data_policy,
            "residency_region": organization.residency_region,
            "country": organization.country,
            "created_at": _iso(organization.created_at),
        },
        profile={
            "user_id": user.user_id,
            "email": user.email,
            "display_name": user.display_name,
            "role": str(claims.get("role", "member")),
            "email_verified": user.email_verified_at is not None,
            "created_at": _iso(user.created_at),
        },
        members=[
            {
                "user_id": member.user_id,
                "email": member.email,
                "role": membership.role,
                "created_at": _iso(member.created_at),
            }
            for member, membership in members
        ],
        api_keys=[
            {
                "key_id": key.key_id,
                "name": key.name,
                "prefix": key.prefix,
                "scopes": list(key.scopes),
                "active": key.active,
                "created_at": _iso(key.created_at),
                "last_used_at": _iso(key.last_used_at),
                "revoked_at": _iso(key.revoked_at),
            }
            for key in keys
        ],
        usage=quota.usage_summary(tenant_id),
        subscription=(
            {
                "plan_id": subscription.plan_id,
                "provider": subscription.provider,
                "status": subscription.status,
                "current_period_start": _iso(subscription.current_period_start),
                "current_period_end": _iso(subscription.current_period_end),
                "cancel_at_period_end": bool(subscription.cancel_at_period_end),
            }
            if subscription is not None
            else None
        ),
        invoices=invoices,
        documents=[
            {
                "doc_id": record.doc_id,
                "title": record.title,
                "domain": record.domain,
                "total_pages": record.total_pages,
                "residency_region": record.residency_region,
                "created_at": record.created_at,
            }
            for record in records
        ],
        documents_total_count=int(total),
        notes=[
            "Document text and derived study content are exported per document "
            "via GET /v1/documents/{doc_id}/data (DPDP access, STORY-034).",
        ],
    )
    store.audit(
        action="account.export",
        tenant_id=tenant_id,
        actor=str(claims["sub"]),
        detail={"documents": int(total), "invoices": len(invoices)},
    )
    return payload


# ------------------------------------------------------------------ api keys
def _key_view(key: Any) -> ApiKeyResponse:
    """Project a stored key into the API shape."""
    return ApiKeyResponse(
        key_id=key.key_id,
        name=key.name,
        prefix=key.prefix,
        scopes=list(key.scopes),
        active=key.active,
        created_at=key.created_at.isoformat(),
        last_used_at=key.last_used_at.isoformat() if key.last_used_at else None,
        revoked_at=key.revoked_at.isoformat() if key.revoked_at else None,
    )


@router.post(
    "/api-keys",
    response_model=ApiKeyCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key (plaintext shown once)",
)
def create_api_key(
    body: ApiKeyCreateRequest,
    claims: Claims,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> ApiKeyCreateResponse:
    """Create an API key for the caller's tenant.

    Args:
        body: Key name and optional scopes.
        claims: Validated JWT claims.
        idempotency_key: Accepted for symmetry; key creation is naturally unique.

    Returns:
        The plaintext key (once) plus its metadata.
    """
    del idempotency_key
    _require_role(claims, "owner", "admin")
    service = get_account_service()
    try:
        plaintext, view = service.create_api_key(
            tenant_id=str(claims["tenant_id"]),
            created_by=str(claims["sub"]),
            name=body.name,
            scopes=body.scopes,
        )
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return ApiKeyCreateResponse(api_key=plaintext, key=_key_view(view))


@router.get(
    "/api-keys",
    response_model=list[ApiKeyResponse],
    summary="List API keys for the caller's organization",
)
def list_api_keys(claims: Claims) -> list[ApiKeyResponse]:
    """List the tenant's API keys (metadata only).

    Args:
        claims: Validated JWT claims.

    Returns:
        The keys, newest first.
    """
    service = get_account_service()
    return [_key_view(key) for key in service.list_api_keys(str(claims["tenant_id"]))]


@router.delete(
    "/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"model": ProblemDetail}},
    summary="Revoke an API key",
)
def revoke_api_key(key_id: str, claims: Claims) -> Response:
    """Revoke one of the tenant's API keys.

    Args:
        key_id: The key to revoke.
        claims: Validated JWT claims.

    Returns:
        An empty 204 response.
    """
    _require_role(claims, "owner", "admin")
    service = get_account_service()
    try:
        service.revoke_api_key(str(claims["tenant_id"]), key_id, str(claims["sub"]))
    except AccountError as exc:
        raise _to_problem(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ------------------------------------------------------------------ members
@router.get(
    "/organizations/members",
    response_model=list[MemberResponse],
    summary="List organization members",
)
def list_members(claims: Claims) -> list[MemberResponse]:
    """List the members of the caller's organization.

    Args:
        claims: Validated JWT claims.

    Returns:
        Members with their roles.
    """
    service = get_account_service()
    rows = service._store.list_members(str(claims["tenant_id"]))  # noqa: SLF001
    return [
        MemberResponse(
            user_id=user.user_id,
            email=user.email,
            role=membership.role,
            created_at=membership.created_at.isoformat(),
        )
        for user, membership in rows
    ]


@router.patch(
    "/organizations/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Change a member's role",
)
def change_member_role(
    user_id: str, body: RoleChangeRequest, claims: Claims
) -> Response:
    """Change a member's role inside the caller's organization.

    Args:
        user_id: The member to change.
        body: The new role.
        claims: Validated JWT claims.

    Returns:
        An empty 204 response.
    """
    _require_role(claims, "owner", "admin")
    tenant_id = str(claims["tenant_id"])
    service = get_account_service()
    membership = service._store.get_membership(tenant_id, user_id)  # noqa: SLF001
    if membership is None:
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="MEMBER_NOT_FOUND",
            title="Not Found",
            detail="no such member in this organization",
        )
    service._store.update_member_role(tenant_id, user_id, body.role)  # noqa: SLF001
    service._store.audit(  # noqa: SLF001
        action="member_role_changed",
        tenant_id=tenant_id,
        actor=str(claims["sub"]),
        target=user_id,
        detail={"role": body.role},
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/organizations/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from the organization",
)
def remove_member(user_id: str, claims: Claims) -> Response:
    """Remove a member from the caller's organization.

    Args:
        user_id: The member to remove.
        claims: Validated JWT claims.

    Returns:
        An empty 204 response.
    """
    _require_role(claims, "owner", "admin")
    tenant_id = str(claims["tenant_id"])
    if user_id == str(claims["sub"]):
        raise ProblemException(
            status_code=status.HTTP_400_BAD_REQUEST,
            code="CANNOT_REMOVE_SELF",
            title="Bad Request",
            detail="transfer ownership before removing yourself",
        )
    service = get_account_service()
    service._store.remove_member(tenant_id, user_id)  # noqa: SLF001
    service._store.audit(  # noqa: SLF001
        action="member_removed", tenant_id=tenant_id, actor=str(claims["sub"]), target=user_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/organizations",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Update billing/organization details",
)
def update_organization(
    body: OrganizationUpdateRequest, claims: Claims
) -> Response:
    """Update the organization's billing identity (name, tax id, address).

    Args:
        body: Fields to update.
        claims: Validated JWT claims.

    Returns:
        An empty 204 response.
    """
    _require_role(claims, "owner", "admin")
    tenant_id = str(claims["tenant_id"])
    service = get_account_service()
    with service._store.transaction() as session:  # noqa: SLF001
        organization = session.get(
            __import__("db.saas_models", fromlist=["Organization"]).Organization,
            tenant_id,
        )
        if organization is None:
            raise unauthorized("the organization no longer exists")
        if body.name is not None:
            organization.name = body.name
        if body.billing_name is not None:
            organization.billing_name = body.billing_name
        if body.tax_id is not None:
            organization.tax_id = body.tax_id
        if body.country is not None:
            organization.country = body.country
        if body.billing_address is not None:
            organization.billing_address = body.billing_address
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------------------- usage, plan
@router.get(
    "/usage",
    response_model=UsageResponse,
    summary="Usage and remaining quota for the current period",
)
def get_usage(claims: Claims) -> UsageResponse:
    """Return the tenant's usage for the current billing period.

    Args:
        claims: Validated JWT claims.

    Returns:
        The usage summary, derived from the ledger.
    """
    quota: QuotaService = get_quota_service()
    payload = quota.usage_summary(str(claims["tenant_id"]))
    return UsageResponse(**payload)


@router.get(
    "/plan",
    response_model=PlanResponse,
    summary="The plan attached to the caller's organization",
)
def get_plan(claims: Claims) -> PlanResponse:
    """Return the caller's current plan.

    Args:
        claims: Validated JWT claims.

    Returns:
        The plan view.
    """
    quota = get_quota_service()
    plan = quota.plan_for(str(claims["tenant_id"]))
    if plan is None:
        raise unauthorized("the organization has no plan")
    return PlanResponse(
        id=plan.plan_id,
        name=plan.display_name,
        audience=plan.audience,
        price_minor=plan.price_minor,
        currency=plan.currency,
        billing_interval=plan.billing_interval,
        included_documents=plan.included_documents,
        included_routing_calls=plan.included_routing_calls,
        included_answer_queries=plan.included_answer_queries,
        included_storage_mb=plan.included_storage_mb,
        overage_routing_call_micro_usd=plan.overage_routing_call_micro_usd,
        features=dict(plan.features or {}),
    )


@router.get(
    "/plans",
    response_model=list[PlanResponse],
    summary="Public plan catalogue (pricing page data source)",
)
def list_plans(audience: str | None = None) -> list[PlanResponse]:
    """Return the plan catalogue that the public pricing page renders.

    Args:
        audience: Optional ``personal`` | ``enterprise`` filter.

    Returns:
        The plans in display order.
    """
    from backend.app.accounts.store import get_accounts_store

    plans = get_accounts_store().list_plans(audience)
    return [
        PlanResponse(
            id=plan.plan_id,
            name=plan.display_name,
            audience=plan.audience,
            price_minor=plan.price_minor,
            currency=plan.currency,
            billing_interval=plan.billing_interval,
            included_documents=plan.included_documents,
            included_routing_calls=plan.included_routing_calls,
            included_answer_queries=plan.included_answer_queries,
            included_storage_mb=plan.included_storage_mb,
            overage_routing_call_micro_usd=plan.overage_routing_call_micro_usd,
            features=dict(plan.features or {}),
        )
        for plan in plans
    ]
