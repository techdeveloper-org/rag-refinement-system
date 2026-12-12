"""Quota enforcement + usage metering for the data-plane endpoints (ADR-0009).

Why middleware rather than a per-endpoint dependency: the rule "every billable
action is metered exactly once" must hold even for endpoints added later, and the
metered set is a property of the *route*, not of a handler's arguments.

Behaviour:
    1. Only ``/v1/route``, ``/v1/answer`` and ``POST /v1/documents`` are metered;
       everything else passes through untouched (probes, docs, account endpoints).
    2. The principal is resolved with the same code the endpoints use. If the
       request is unauthenticated the middleware does nothing and the endpoint
       answers 401 -- metering must never be the reason a caller sees a 401.
    3. Quota is checked *before* the handler runs. A refusal is a RFC 7807 429 with
       ``plan``, ``limit``, ``used``, ``reset_at`` and ``upgrade_url``.
    4. The ledger row is written only when the handler succeeded (< 400). The
       idempotency key is the caller's ``Idempotency-Key`` header when present,
       otherwise a fresh request id, so retries never double-bill.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from backend.app.metering.quota import (
    EVENT_ANSWER,
    EVENT_DOCUMENT,
    EVENT_ROUTING,
    QuotaDecision,
    QuotaService,
    get_quota_service,
)
from backend.app.security.auth import resolve_principal
from backend.app.settings import Settings, get_settings

__all__ = ["MeteringMiddleware", "METERED_ROUTES"]


def _metrics() -> Any:
    """Return the in-process metrics registry (imported lazily to avoid a cycle)."""
    from backend.app.productization.metrics import get_metrics

    return get_metrics()

_log = logging.getLogger(__name__)

METERED_ROUTES: dict[tuple[str, str], str] = {
    ("POST", "/v1/route"): EVENT_ROUTING,
    ("POST", "/v1/answer"): EVENT_ANSWER,
    ("POST", "/v1/documents"): EVENT_DOCUMENT,
}
"""``(method, path) -> ledger event type`` for the billable data-plane calls."""


def _problem(
    status: int,
    code: str,
    title: str,
    detail: str,
    extra: dict[str, Any],
) -> JSONResponse:
    """Build an RFC 7807 problem response with extension members.

    Args:
        status: HTTP status.
        code: Stable machine-readable code.
        title: Short summary.
        detail: Occurrence-specific detail.
        extra: Extension members (plan, limit, used, reset_at, upgrade_url).

    Returns:
        A JSONResponse with the ``application/problem+json`` media type.
    """
    body: dict[str, Any] = {
        "type": (
            "https://api.rag-refinement.example.com/problems/"
            + code.lower().replace("_", "-")
        ),
        "title": title,
        "status": status,
        "code": code,
        "detail": detail,
    }
    body.update(extra)
    return JSONResponse(status_code=status, content=body, media_type="application/problem+json")


class MeteringMiddleware(BaseHTTPMiddleware):
    """Enforce quotas before, and append ledger rows after, billable requests.

    Args:
        app: The ASGI application.
        quota: Quota service (injectable for tests).
        settings: Settings (injectable for tests).
    """

    def __init__(
        self,
        app: Any,
        *,
        quota: QuotaService | None = None,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(app)
        self._quota = quota
        self._settings = settings

    @property
    def quota(self) -> QuotaService:
        """Return the (lazily built) quota service."""
        if self._quota is None:
            self._quota = get_quota_service()
        return self._quota

    @property
    def settings(self) -> Settings:
        """Return the (lazily built) settings."""
        if self._settings is None:
            self._settings = get_settings()
        return self._settings

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        """Check quota, run the handler, then meter the successful call.

        Args:
            request: Incoming request.
            call_next: The downstream handler.

        Returns:
            The handler response, or a 429 problem before it runs.
        """
        event_type = METERED_ROUTES.get((request.method, request.url.path))
        if event_type is None:
            return await call_next(request)

        try:
            principal = resolve_principal(request, self.settings)
        except Exception:  # noqa: BLE001 - the endpoint owns authentication
            return await call_next(request)

        request_id = (
            request.headers.get("idempotency-key")
            or request.headers.get("x-request-id")
            or f"req_{uuid.uuid4().hex}"
        )

        try:
            decision: QuotaDecision = self.quota.check(principal.tenant_id, event_type)
        except Exception:  # noqa: BLE001 - a metering fault must not break the API
            _log.warning("quota check failed; allowing the request", exc_info=True)
            _metrics().increment("rag_quota_errors_total", route=request.url.path)
            return await call_next(request)

        if not decision.allowed:
            _log.info(
                "quota exceeded tenant=%s event=%s used=%s limit=%s",
                principal.tenant_id,
                event_type,
                decision.used,
                decision.limit,
            )
            return _problem(
                429,
                "QUOTA_EXCEEDED",
                "Plan quota exceeded",
                (
                    f"the {decision.plan.plan_name if decision.plan else 'current'} plan "
                    f"includes {decision.limit} {event_type.replace('_', ' ')} per period"
                ),
                decision.problem_context(),
            )

        response = await call_next(request)
        if response.status_code < 400:
            try:
                self.quota.debit(
                    tenant_id=principal.tenant_id,
                    event_type=event_type,
                    idempotency_key=f"{event_type}:{request_id}",
                    request_id=request_id,
                    metadata={
                        "path": request.url.path,
                        "overage": decision.overage,
                        "cost_micro_usd": decision.overage_micro_usd,
                    },
                    cost_micro_usd=decision.overage_micro_usd,
                )
            except Exception:  # noqa: BLE001 - never fail a served request
                _log.warning("usage debit failed tenant=%s", principal.tenant_id, exc_info=True)
                _metrics().increment(
                    "rag_usage_debit_failures_total", event_type=event_type
                )
        response.headers["X-Usage-Plan"] = (
            decision.plan.plan_id if decision.plan is not None else "unknown"
        )
        if decision.limit is not None:
            response.headers["X-Usage-Remaining"] = str(decision.remaining or 0)
        return response
