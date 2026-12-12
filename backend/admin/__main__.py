"""Operator CLI.

Commands:
    tenants                       list tenants with plan/status
    usage --tenant <id>           current-period usage from the ledger
    suspend --tenant <id>         stop a tenant (keeps data)
    unsuspend --tenant <id>       reactivate
    set-plan --tenant <id> --plan <plan_id>
    keys --tenant <id>            list API keys (prefixes only)
    dead-letters                  show failed billing webhooks
    reconcile                     re-drive dead letters + expire grace periods
    seed-plans                    insert/update the plan catalogue
    rollups [--day YYYY-MM-DD]    rebuild daily usage rollups

Every mutation writes an audit row with actor ``cli:<user>``.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import getpass
import json
import sys
from typing import Any


def _store() -> Any:
    from backend.app.accounts.store import get_accounts_store

    return get_accounts_store()


def _actor() -> str:
    try:
        return f"cli:{getpass.getuser()}"
    except Exception:  # noqa: BLE001 - no interactive user (cron)
        return "cli:unknown"


def cmd_tenants(args: argparse.Namespace) -> int:
    """List tenants."""
    store = _store()
    rows = store.list_organizations(limit=args.limit)
    if args.json:
        print(json.dumps([_org_dict(row) for row in rows], indent=2))
        return 0
    print(f"{'tenant_id':26} {'plan':12} {'status':10} name")
    for row in rows:
        print(f"{row.tenant_id:26} {row.plan_id:12} {row.status:10} {row.name}")
    return 0


def _org_dict(row: Any) -> dict[str, Any]:
    """Return the JSON view of an organization row."""
    return {
        "tenant_id": row.tenant_id,
        "name": row.name,
        "slug": row.slug,
        "plan_id": row.plan_id,
        "status": row.status,
        "country": row.country,
        "data_policy": row.data_policy,
        "created_at": row.created_at.isoformat(),
    }


def cmd_usage(args: argparse.Namespace) -> int:
    """Show usage for one tenant."""
    from backend.app.metering.quota import get_quota_service

    summary = get_quota_service().usage_summary(args.tenant)
    print(json.dumps(summary, indent=2))
    return 0


def cmd_suspend(args: argparse.Namespace) -> int:
    """Suspend a tenant."""
    store = _store()
    store.set_organization_status(args.tenant, "suspended")
    store.audit(
        action="tenant_suspended", tenant_id=args.tenant, actor=_actor(), target=args.tenant
    )
    print(f"suspended {args.tenant}")
    return 0


def cmd_unsuspend(args: argparse.Namespace) -> int:
    """Reactivate a tenant."""
    store = _store()
    store.set_organization_status(args.tenant, "active")
    store.audit(
        action="tenant_unsuspended", tenant_id=args.tenant, actor=_actor(), target=args.tenant
    )
    print(f"reactivated {args.tenant}")
    return 0


def cmd_set_plan(args: argparse.Namespace) -> int:
    """Move a tenant to another plan."""
    from backend.app.billing.service import get_billing_service

    result = get_billing_service().apply_plan_change(
        tenant_id=args.tenant, plan_id=args.plan, prorate=False
    )
    print(json.dumps(result, indent=2))
    return 0


def cmd_keys(args: argparse.Namespace) -> int:
    """List a tenant's API keys (never the digest)."""
    store = _store()
    for key in store.list_api_keys(args.tenant):
        state = "active" if key.active else "revoked"
        print(f"{key.key_id:22} {key.prefix or '-':10} {state:8} {key.name or ''}")
    return 0


def cmd_dead_letters(args: argparse.Namespace) -> int:
    """Show unresolved billing dead letters."""
    from db.saas_models import BillingDeadLetter
    from sqlalchemy import select

    store = _store()
    with store.transaction() as session:
        rows = list(
            session.scalars(
                select(BillingDeadLetter)
                .where(BillingDeadLetter.resolved_at.is_(None))
                .order_by(BillingDeadLetter.created_at.desc())
                .limit(args.limit)
            )
        )
    for row in rows:
        print(
            f"{row.created_at.isoformat()} {row.provider} {row.event_type} "
            f"{row.event_id} :: {row.error[:120]}"
        )
    if not rows:
        print("no unresolved dead letters")
    return 0


def cmd_reconcile(args: argparse.Namespace) -> int:
    """Re-drive dead letters and expire grace periods."""
    from backend.app.billing.service import get_billing_service

    print(json.dumps(get_billing_service().reconcile(), indent=2))
    return 0


def cmd_seed_plans(args: argparse.Namespace) -> int:
    """Insert or update the plan catalogue."""
    from backend.app.accounts.plans import seed_plans

    print(f"seeded {seed_plans()} plan(s)")
    return 0


def cmd_rollups(args: argparse.Namespace) -> int:
    """Rebuild daily usage rollups."""
    from backend.app.metering.quota import get_quota_service

    day = _dt.date.fromisoformat(args.day) if args.day else None
    print(f"wrote {get_quota_service().reconcile_rollups(day)} rollup row(s)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser."""
    parser = argparse.ArgumentParser(prog="python -m backend.admin", description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    sub = parser.add_subparsers(dest="command", required=True)

    tenants = sub.add_parser("tenants", help="list tenants")
    tenants.add_argument("--limit", type=int, default=50)
    tenants.set_defaults(func=cmd_tenants)

    usage = sub.add_parser("usage", help="show one tenant's usage")
    usage.add_argument("--tenant", required=True)
    usage.set_defaults(func=cmd_usage)

    suspend = sub.add_parser("suspend", help="suspend a tenant")
    suspend.add_argument("--tenant", required=True)
    suspend.set_defaults(func=cmd_suspend)

    unsuspend = sub.add_parser("unsuspend", help="reactivate a tenant")
    unsuspend.add_argument("--tenant", required=True)
    unsuspend.set_defaults(func=cmd_unsuspend)

    set_plan = sub.add_parser("set-plan", help="change a tenant's plan")
    set_plan.add_argument("--tenant", required=True)
    set_plan.add_argument("--plan", required=True)
    set_plan.set_defaults(func=cmd_set_plan)

    keys = sub.add_parser("keys", help="list a tenant's API keys")
    keys.add_argument("--tenant", required=True)
    keys.set_defaults(func=cmd_keys)

    dead = sub.add_parser("dead-letters", help="show failed billing webhooks")
    dead.add_argument("--limit", type=int, default=20)
    dead.set_defaults(func=cmd_dead_letters)

    reconcile = sub.add_parser("reconcile", help="re-drive + expire grace periods")
    reconcile.set_defaults(func=cmd_reconcile)

    seed = sub.add_parser("seed-plans", help="insert/update the plan catalogue")
    seed.set_defaults(func=cmd_seed_plans)

    rollups = sub.add_parser("rollups", help="rebuild daily usage rollups")
    rollups.add_argument("--day", default="")
    rollups.set_defaults(func=cmd_rollups)
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point.

    Args:
        argv: Argument vector.

    Returns:
        Process exit code.
    """
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
