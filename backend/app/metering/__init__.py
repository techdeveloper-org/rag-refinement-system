"""Metering and quota enforcement (ADR-0009).

The ledger is the source of truth; quotas are derived from it at request time.
Nothing here caches a counter that could drift from the ledger.
"""

from __future__ import annotations

from backend.app.metering.quota import (
    EVENT_ANSWER,
    EVENT_DOCUMENT,
    EVENT_INDEXED_PAGE,
    EVENT_ROUTING,
    QuotaDecision,
    QuotaService,
    get_quota_service,
)

__all__ = [
    "EVENT_ANSWER",
    "EVENT_DOCUMENT",
    "EVENT_INDEXED_PAGE",
    "EVENT_ROUTING",
    "QuotaDecision",
    "QuotaService",
    "get_quota_service",
]
