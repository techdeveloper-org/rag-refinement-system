"""Billing endpoints: checkout, portal, webhooks, plan change, invoices (ADR-0003).

The webhook endpoint is unauthenticated by design (the provider calls it) and is
protected by the provider signature instead; it always answers 2xx once the event is
stored, so a transient internal failure is retried by the reconciliation job rather
than by the provider hammering us.

Live payment keys must never be used from tests or local runs: the default
``BILLING_PROVIDER`` is ``fake``, and ``/v1/billing/dev/simulate`` refuses to run
unless the fake provider is configured.
"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, status
from pydantic import BaseModel, Field

from backend.app.api.accounts import Claims, ProblemDetail, _require_role, get_account_service
from backend.app.billing.providers import BillingError
from backend.app.billing.service import BillingService, get_billing_service
from backend.app.errors import ProblemException, unauthorized
from backend.app.settings import get_settings

__all__ = ["router"]

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/billing", tags=["billing"])


class CheckoutRequest(BaseModel):
    """Plan checkout request."""

    plan_id: str = Field(min_length=1, max_length=40)


class CheckoutResponse(BaseModel):
    """Hosted checkout details."""

    url: str
    session_id: str
    provider: str
    plan_id: str


class PlanChangeRequest(BaseModel):
    """Immediate plan change request."""

    plan_id: str = Field(min_length=1, max_length=40)
    prorate: bool = True


class PlanChangeResponse(BaseModel):
    """Result of a plan change."""

    previous_plan: str | None
    plan: str
    prorated: bool


class PortalResponse(BaseModel):
    """Customer portal URL."""

    url: str


class InvoiceResponse(BaseModel):
    """An invoice."""

    invoice_id: str
    number: str
    period_start: str
    period_end: str
    subtotal_minor: int
    tax_minor: int
    total_minor: int
    currency: str
    status: str
    line_items: list[dict[str, Any]]


class SimulateRequest(BaseModel):
    """Fake-provider event injection (dev/test only)."""

    tenant_id: str
    event_type: str = Field(
        pattern=(
            "^(subscription\\.activated|subscription\\.updated|payment\\.failed"
            "|payment\\.succeeded|subscription\\.canceled)$"
        )
    )
    plan_id: str | None = None
    event_id: str | None = None


def _service() -> BillingService:
    """Return the process-wide billing service."""
    return get_billing_service()


def _billing_problem(exc: BillingError) -> ProblemException:
    """Translate a :class:`BillingError` into an RFC 7807 problem."""
    return ProblemException(
        status_code=exc.status or 502,
        code="BILLING_ERROR",
        title="Payment provider error",
        detail=str(exc).split(":")[0],
    )


@router.post(
    "/checkout",
    response_model=CheckoutResponse,
    responses={400: {"model": ProblemDetail}, 502: {"model": ProblemDetail}},
    summary="Start a hosted checkout for a plan",
)
def create_checkout(body: CheckoutRequest, claims: Claims) -> CheckoutResponse:
    """Create a hosted checkout session for the caller's organization.

    Args:
        body: Target plan.
        claims: Validated JWT claims.

    Returns:
        The checkout URL and session id.
    """
    _require_role(claims, "owner", "admin")
    settings = get_settings()
    service = _service()
    account = get_account_service()
    store = account._store  # noqa: SLF001 - same package
    user = store.get_user(str(claims["sub"]))
    if user is None:
        raise unauthorized("the account no longer exists")
    try:
        context = service.start_checkout(
            tenant_id=str(claims["tenant_id"]),
            plan_id=body.plan_id,
            customer_email=user.email,
            success_url=settings.billing_success_url,
            cancel_url=settings.billing_cancel_url,
        )
    except BillingError as exc:
        raise _billing_problem(exc) from exc
    return CheckoutResponse(
        url=context.url,
        session_id=context.session_id,
        provider=context.provider,
        plan_id=context.plan_id,
    )


@router.post(
    "/portal",
    response_model=PortalResponse,
    summary="Open the customer billing portal",
)
def create_portal(claims: Claims) -> PortalResponse:
    """Return a hosted portal URL (or the in-app page for providers without one).

    Args:
        claims: Validated JWT claims.

    Returns:
        The portal URL.
    """
    _require_role(claims, "owner", "admin")
    settings = get_settings()
    try:
        url = _service().portal_url(str(claims["tenant_id"]), settings.billing_success_url)
    except BillingError as exc:
        raise _billing_problem(exc) from exc
    return PortalResponse(url=url)


@router.post(
    "/plan",
    response_model=PlanChangeResponse,
    summary="Change the plan immediately",
)
def change_plan(body: PlanChangeRequest, claims: Claims) -> PlanChangeResponse:
    """Change the tenant's plan (upgrade/downgrade), recording the intent.

    Args:
        body: Target plan and proration flag.
        claims: Validated JWT claims.

    Returns:
        The previous and new plan ids.
    """
    _require_role(claims, "owner", "admin")
    try:
        result = _service().apply_plan_change(
            tenant_id=str(claims["tenant_id"]),
            plan_id=body.plan_id,
            prorate=body.prorate,
        )
    except BillingError as exc:
        raise _billing_problem(exc) from exc
    return PlanChangeResponse(
        previous_plan=result["previous_plan"],
        plan=result["plan"],
        prorated=bool(result["prorated"]),
    )


@router.post(
    "/cancel",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Cancel at the end of the current period",
)
def cancel_subscription(claims: Claims) -> dict[str, Any]:
    """Mark the subscription to end at the period end.

    Args:
        claims: Validated JWT claims.

    Returns:
        ``{"status": "cancel_scheduled"}`` or a 404 problem when there is nothing to
        cancel.
    """
    _require_role(claims, "owner", "admin")
    if not _service().cancel_at_period_end(str(claims["tenant_id"])):
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="NO_SUBSCRIPTION",
            title="Not Found",
            detail="this organization has no paid subscription",
        )
    return {"status": "cancel_scheduled"}


@router.post(
    "/resume",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Undo a scheduled cancellation",
)
def resume_subscription(claims: Claims) -> dict[str, Any]:
    """Undo a pending cancellation.

    Args:
        claims: Validated JWT claims.

    Returns:
        ``{"status": "resumed"}``.
    """
    _require_role(claims, "owner", "admin")
    if not _service().resume(str(claims["tenant_id"])):
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="NO_SUBSCRIPTION",
            title="Not Found",
            detail="this organization has no paid subscription",
        )
    return {"status": "resumed"}


@router.get(
    "/invoices",
    response_model=list[InvoiceResponse],
    summary="List invoices for the organization",
)
def list_invoices(claims: Claims) -> list[InvoiceResponse]:
    """Return the tenant's invoices.

    Args:
        claims: Validated JWT claims.

    Returns:
        Invoices, newest first.
    """
    invoices = _service().list_invoices(str(claims["tenant_id"]))
    return [
        InvoiceResponse(
            invoice_id=invoice.invoice_id,
            number=invoice.number,
            period_start=invoice.period_start.isoformat(),
            period_end=invoice.period_end.isoformat(),
            subtotal_minor=invoice.subtotal_minor,
            tax_minor=invoice.tax_minor,
            total_minor=invoice.total_minor,
            currency=invoice.currency,
            status=invoice.status,
            line_items=list(invoice.line_items or []),
        )
        for invoice in invoices
    ]


@router.post(
    "/invoices",
    response_model=InvoiceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Issue a draft invoice for the current period",
)
def issue_invoice(claims: Claims) -> InvoiceResponse:
    """Generate an invoice for the current period (operator/owner action).

    Args:
        claims: Validated JWT claims.

    Returns:
        The created invoice.
    """
    _require_role(claims, "owner", "admin")
    try:
        invoice = _service().issue_invoice(str(claims["tenant_id"]))
    except BillingError as exc:
        raise _billing_problem(exc) from exc
    return InvoiceResponse(
        invoice_id=invoice.invoice_id,
        number=invoice.number,
        period_start=invoice.period_start.isoformat(),
        period_end=invoice.period_end.isoformat(),
        subtotal_minor=invoice.subtotal_minor,
        tax_minor=invoice.tax_minor,
        total_minor=invoice.total_minor,
        currency=invoice.currency,
        status=invoice.status,
        line_items=list(invoice.line_items or []),
    )


@router.post(
    "/webhook/{provider}",
    status_code=status.HTTP_200_OK,
    summary="Provider webhook receiver (signature verified)",
    include_in_schema=True,
)
async def webhook(
    provider: str,
    request: Request,
    stripe_signature: Annotated[str | None, Header(alias="Stripe-Signature")] = None,
    razorpay_signature: Annotated[str | None, Header(alias="X-Razorpay-Signature")] = None,
    fake_signature: Annotated[str | None, Header(alias="X-Fake-Signature")] = None,
) -> dict[str, Any]:
    """Verify and apply a provider webhook.

    Args:
        provider: The provider path segment (must match the configured provider).
        request: Incoming request (raw body).
        stripe_signature: Stripe signature header.
        razorpay_signature: Razorpay signature header.
        fake_signature: Fake-provider signature header (tests).

    Returns:
        ``{"status": ...}``; always 200 for a verified event so the provider does
        not retry.
    """
    settings = get_settings()
    configured = settings.billing_provider
    if provider != configured:
        raise ProblemException(
            status_code=status.HTTP_404_NOT_FOUND,
            code="UNKNOWN_PROVIDER",
            title="Not Found",
            detail="no such billing provider is configured",
        )
    payload = await request.body()
    headers = {
        "stripe-signature": stripe_signature or "",
        "x-razorpay-signature": razorpay_signature or "",
        "x-fake-signature": fake_signature or "",
        "content-type": request.headers.get("content-type", ""),
    }
    try:
        return _service().handle_webhook(payload, headers)
    except BillingError as exc:
        raise _billing_problem(exc) from exc


@router.post(
    "/dev/simulate",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Inject a fake-provider event (dev/test only)",
    responses={403: {"model": ProblemDetail}},
)
def simulate_event(body: SimulateRequest, claims: Claims) -> dict[str, Any]:
    """Sign and deliver a fake webhook event through the real handler.

    Refused unless ``BILLING_PROVIDER=fake``, so this endpoint can never move money
    on a live account.

    Args:
        body: The event to simulate.
        claims: Validated JWT claims (owner/admin).

    Returns:
        The handler outcome.
    """
    _require_role(claims, "owner", "admin")
    settings = get_settings()
    if settings.billing_provider != "fake":
        raise ProblemException(
            status_code=status.HTTP_403_FORBIDDEN,
            code="DEV_ENDPOINT_DISABLED",
            title="Forbidden",
            detail="the simulation endpoint only runs with BILLING_PROVIDER=fake",
        )
    import json

    from backend.app.billing.providers import FakeBillingProvider

    provider = FakeBillingProvider()
    if str(body.tenant_id) != str(claims["tenant_id"]):
        raise _billing_problem(
            BillingError("tenant mismatch", provider="fake", status=403)
        )
    import secrets

    payload = json.dumps(
        {
            "event_id": body.event_id or f"evt_fake_{secrets.token_hex(8)}",
            "event_type": body.event_type,
            "tenant_id": body.tenant_id,
            "plan_id": body.plan_id,
            "subscription_id": f"sub_fake_{secrets.token_hex(4)}",
            "period_end": None,
        }
    ).encode()
    return _service().handle_webhook(
        payload, {"x-fake-signature": provider.sign(payload)}
    )


@router.post(
    "/reconcile",
    summary="Re-drive failed webhooks and expire grace periods (operator)",
)
def reconcile(claims: Claims) -> dict[str, int]:
    """Run the reconciliation job on demand.

    Args:
        claims: Validated JWT claims (owner/admin).

    Returns:
        Counts from the reconciliation run.
    """
    _require_role(claims, "owner", "admin")
    return _service().reconcile()


def get_billing_service_dependency() -> BillingService:
    """FastAPI dependency wrapper around :func:`_service`.

    Returns:
        The billing service.
    """
    return _service()
