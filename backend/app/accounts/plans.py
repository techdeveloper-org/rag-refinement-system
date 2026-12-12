"""Plan catalogue seeds (the PRD section 17 hypothesis, as data).

These rows are duplicated in ``migrations/010_tenancy_identity_metering.sql``
(which is what a PostgreSQL deployment runs) and here (so the SQLite dev stack,
the tests and the seed CLI agree). ``tests/saas/test_plans_seed.py`` asserts the
two stay identical, which is what prevents the classic "dev says Pro is $12, prod
says $15" drift.

Pricing is configuration: change the values here and in the migration, then
redeploy. Nothing in the code branches on a plan id except the downgrade target.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select

from backend.app.accounts.store import AccountsStore, get_accounts_store
from db.saas_models import Plan

__all__ = ["PLAN_SEEDS", "seed_plans", "seed_plans_if_empty"]

_log = logging.getLogger(__name__)

PLAN_SEEDS: list[dict[str, Any]] = [
    {
        "plan_id": "free",
        "display_name": "Free",
        "audience": "personal",
        "included_documents": 3,
        "included_storage_mb": 512,
        "included_routing_calls": 0,
        "included_answer_queries": 50,
        "price_minor": 0,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 0,
        "overage_indexed_page_micro_usd": 0,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 20,
        "max_upload_bytes": 10_485_760,
        "max_document_pages": 200,
        "features": {"api_access": False, "support": "community"},
        "sort_order": 1,
    },
    {
        "plan_id": "pro",
        "display_name": "Pro",
        "audience": "personal",
        "included_documents": 50,
        "included_storage_mb": 5120,
        "included_routing_calls": 0,
        "included_answer_queries": 1000,
        "price_minor": 1200,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 0,
        "overage_indexed_page_micro_usd": 0,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 60,
        "max_upload_bytes": 26_214_400,
        "max_document_pages": 1000,
        "features": {"api_access": True, "support": "email"},
        "sort_order": 2,
    },
    {
        "plan_id": "power",
        "display_name": "Power",
        "audience": "personal",
        "included_documents": None,
        "included_storage_mb": None,
        "included_routing_calls": 0,
        "included_answer_queries": 10_000,
        "price_minor": 2900,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 0,
        "overage_indexed_page_micro_usd": 0,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 120,
        "max_upload_bytes": 52_428_800,
        "max_document_pages": 2000,
        "features": {"api_access": True, "support": "priority"},
        "sort_order": 3,
    },
    {
        "plan_id": "starter",
        "display_name": "Starter",
        "audience": "enterprise",
        "included_documents": None,
        "included_storage_mb": 5120,
        "included_routing_calls": 50_000,
        "included_answer_queries": 1000,
        "price_minor": 29_900,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 3000,
        "overage_indexed_page_micro_usd": 10_000,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 300,
        "max_upload_bytes": 52_428_800,
        "max_document_pages": 3000,
        "features": {"sla": False, "collections": True, "webhooks": False},
        "sort_order": 10,
    },
    {
        "plan_id": "growth",
        "display_name": "Growth",
        "audience": "enterprise",
        "included_documents": None,
        "included_storage_mb": 25_600,
        "included_routing_calls": 250_000,
        "included_answer_queries": 5000,
        "price_minor": 99_900,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 3000,
        "overage_indexed_page_micro_usd": 10_000,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 1200,
        "max_upload_bytes": 104_857_600,
        "max_document_pages": 5000,
        "features": {"sla": True, "collections": True, "webhooks": True},
        "sort_order": 11,
    },
    {
        "plan_id": "enterprise",
        "display_name": "Enterprise",
        "audience": "enterprise",
        "included_documents": None,
        "included_storage_mb": None,
        "included_routing_calls": None,
        "included_answer_queries": None,
        "price_minor": 0,
        "currency": "USD",
        "billing_interval": "month",
        "overage_routing_call_micro_usd": 0,
        "overage_indexed_page_micro_usd": 0,
        "overage_answer_query_micro_usd": 0,
        "rate_limit_per_minute": 3000,
        "max_upload_bytes": 209_715_200,
        "max_document_pages": 20_000,
        "features": {
            "sla": True,
            "collections": True,
            "webhooks": True,
            "no_third_party": True,
        },
        "sort_order": 12,
    },
]


def seed_plans(store: AccountsStore | None = None) -> int:
    """Insert or update the plan catalogue (idempotent).

    Args:
        store: Accounts store (defaults to the process-wide one).

    Returns:
        Number of plans written.
    """
    target = store or get_accounts_store()
    written = 0
    with target.transaction() as session:
        for seed in PLAN_SEEDS:
            existing = session.get(Plan, seed["plan_id"])
            if existing is None:
                session.add(Plan(**seed))
            else:
                for key, value in seed.items():
                    setattr(existing, key, value)
            written += 1
    return written


def seed_plans_if_empty(store: AccountsStore | None = None) -> int:
    """Seed the catalogue only when the table is empty (startup hook).

    Args:
        store: Accounts store (defaults to the process-wide one).

    Returns:
        Number of plans written (0 when the catalogue already exists).
    """
    target = store or get_accounts_store()
    try:
        with target.transaction() as session:
            count = session.scalar(select(func.count()).select_from(Plan)) or 0
        if count:
            return 0
        return seed_plans(target)
    except Exception:  # noqa: BLE001 - a missing table must not stop the app
        _log.warning("could not seed the plan catalogue", exc_info=True)
        return 0


def main() -> int:  # pragma: no cover - CLI
    """Seed the catalogue from the command line."""
    import argparse

    parser = argparse.ArgumentParser(description="Seed the plan catalogue")
    parser.parse_args()
    written = seed_plans()
    print(f"seeded {written} plan(s)")
    return 0
