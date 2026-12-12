"""Billing: provider abstraction, webhook state machine, invoices (ADR-0003).

Modules:
    providers: ``BillingProvider`` implementations (Stripe, Razorpay, fake).
    service:   the state machine that turns provider events into subscription and
               plan changes, idempotently and with a dead-letter path.
    invoices:  invoice numbering and totals (tax is applied from config; the
               accountant owns the rate).
"""

from __future__ import annotations

from backend.app.billing.providers import (
    BillingError,
    BillingProvider,
    CheckoutSession,
    ProviderEvent,
    build_billing_provider,
)
from backend.app.billing.service import BillingService, get_billing_service

__all__ = [
    "BillingError",
    "BillingProvider",
    "BillingService",
    "CheckoutSession",
    "ProviderEvent",
    "build_billing_provider",
    "get_billing_service",
]
