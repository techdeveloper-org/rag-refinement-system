"""Tests for the operator CLI (``python -m backend.admin``).

The CLI is a thin shell over services that are tested elsewhere, so what matters here is
that each command (a) reaches the right service, (b) prints something an operator can read,
and (c) never leaks a key digest or a plaintext secret.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.admin.__main__ import build_parser, main
from backend.app.accounts.plans import seed_plans


@pytest.fixture()
def cli_db(
    store: Any, plans: Any, account_service: Any, quota_service: Any, billing_service: Any
) -> Any:
    """A store with plans seeded and exactly one organization to operate on."""
    account_service.signup(
        email="owner@acme.test",
        password=TEST_PASSWORD,
        organization_name="Acme Testing",
        country="IN",
    )
    return store


TEST_PASSWORD = "correct-horse-battery-staple"  # noqa: S105 - test-only credential


class TestParser:
    """Argument parsing and command wiring."""

    def test_every_subcommand_is_registered(self) -> None:
        parser = build_parser()
        actions = [
            action for action in parser._actions if hasattr(action, "choices") and action.choices
        ]
        choices = actions[-1].choices or ()
        subcommands = set(choices)
        assert {
            "tenants",
            "usage",
            "suspend",
            "unsuspend",
            "set-plan",
            "keys",
            "dead-letters",
            "reconcile",
            "seed-plans",
            "rollups",
        } <= subcommands

    def test_missing_command_exits_non_zero(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args([])


class TestTenants:
    """Listing and changing tenant state."""

    def test_tenants_lists_the_signed_up_organization(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--json", "tenants"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert isinstance(payload, list)
        assert {row["plan_id"] for row in payload} >= {"free"}

    def test_tenants_human_output_has_a_header(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main(["tenants"])
        out = capsys.readouterr().out
        assert "tenant_id" in out and "plan" in out

    def test_suspend_then_unsuspend(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from backend.app.accounts.store import get_accounts_store

        store = get_accounts_store()
        tenant = store.list_organizations(limit=1)[0].tenant_id

        assert main(["suspend", "--tenant", tenant]) == 0
        suspended = store.get_organization(tenant)
        assert suspended is not None and suspended.status == "suspended"
        assert main(["unsuspend", "--tenant", tenant]) == 0
        active = store.get_organization(tenant)
        assert active is not None and active.status == "active"
        assert "suspended" in capsys.readouterr().out


class TestSecrets:
    """The CLI must never print a credential."""

    def test_keys_lists_prefixes_only(
        self, cli_db: Any, account_service: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from backend.app.accounts.store import get_accounts_store

        store = get_accounts_store()
        tenant = store.list_organizations(limit=1)[0].tenant_id
        user_id = store.list_members(tenant)[0][0].user_id
        plaintext, view = account_service.create_api_key(
            tenant_id=tenant, created_by=user_id, name="cli-test"
        )
        created = {"api_key": plaintext, "prefix": str(view.prefix)}

        assert main(["keys", "--tenant", tenant]) == 0
        out = capsys.readouterr().out
        assert created["prefix"] in out
        assert created["api_key"] not in out
        assert created["api_key"].split("_", 2)[-1] not in out


class TestUsageAndBillingCommands:
    """Usage, dead letters, reconcile, rollups and plan seeding."""

    def test_usage_prints_the_ledger_summary(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from backend.app.accounts.store import get_accounts_store

        tenant = get_accounts_store().list_organizations(limit=1)[0].tenant_id
        assert main(["usage", "--tenant", tenant]) == 0
        summary = json.loads(capsys.readouterr().out)
        assert summary["plan"]["id"] == "free"
        assert "usage" in summary and "period" in summary

    def test_dead_letters_reports_none_as_a_sentence(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["dead-letters"]) == 0
        assert "no unresolved dead letters" in capsys.readouterr().out

    def test_reconcile_returns_a_report(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["reconcile"]) == 0
        result = json.loads(capsys.readouterr().out)
        assert isinstance(result, dict)

    def test_rollups_writes_rows_for_today(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["rollups"]) == 0
        assert "rollup" in capsys.readouterr().out

    def test_seed_plans_is_idempotent(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert seed_plans() >= 1
        assert main(["seed-plans"]) == 0
        assert "plan(s)" in capsys.readouterr().out

    def test_set_plan_moves_the_tenant(
        self, cli_db: Any, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from backend.app.accounts.store import get_accounts_store

        store = get_accounts_store()
        tenant = store.list_organizations(limit=1)[0].tenant_id
        assert main(["set-plan", "--tenant", tenant, "--plan", "pro"]) == 0
        capsys.readouterr()
        organization = store.get_organization(tenant)
        assert organization is not None and organization.plan_id == "pro"
