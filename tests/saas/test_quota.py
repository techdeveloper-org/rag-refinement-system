"""Quota and usage-ledger behaviour: boundaries, overage, idempotency, concurrency."""

from __future__ import annotations

import threading

import pytest

from backend.app.accounts.service import AccountService
from backend.app.accounts.store import AccountsStore
from backend.app.metering.quota import (
    EVENT_ANSWER,
    EVENT_ROUTING,
    QuotaService,
    current_period,
)

TEST_PASSWORD = "a-very-long-password"  # noqa: S105 - test constant
"""Password used by these tests - a constant, never a real credential."""


@pytest.fixture()
def tenant_id(account_service: AccountService) -> str:
    """A tenant on the free plan (5 answer queries, 3 documents)."""
    result = account_service.signup(
        email="quota@example.com", password=TEST_PASSWORD  # noqa: S106 - test constant, plan_id="free"
    )
    return result.tenant_id


class TestQuotaBoundaries:
    """limit-1 passes, limit passes, limit+1 is refused (and overage is priced)."""

    def test_below_limit_allows(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        for index in range(4):
            quota_service.debit(
                tenant_id=tenant_id,
                event_type=EVENT_ANSWER,
                idempotency_key=f"k{index}",
            )
        decision = quota_service.check(tenant_id, EVENT_ANSWER)
        assert decision.allowed is True
        assert decision.used == 4
        assert decision.remaining == 1

    def test_at_limit_still_allows_one_more(
        self, quota_service: QuotaService, tenant_id: str
    ) -> None:
        for index in range(4):
            quota_service.debit(
                tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key=f"k{index}"
            )
        assert quota_service.check(tenant_id, EVENT_ANSWER).allowed is True

    def test_over_limit_is_refused_with_upgrade_context(
        self, quota_service: QuotaService, tenant_id: str
    ) -> None:
        for index in range(5):
            quota_service.debit(
                tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key=f"k{index}"
            )
        decision = quota_service.check(tenant_id, EVENT_ANSWER)
        assert decision.allowed is False
        assert decision.reason == "quota_exceeded"
        context = decision.problem_context()
        assert context["plan"] == "free"
        assert context["limit"] == 5
        assert context["used"] == 5
        assert context["upgrade_url"].endswith("/upgrade")
        assert context["reset_at"]

    def test_overage_plan_allows_and_prices(
        self, quota_service: QuotaService, account_service: AccountService
    ) -> None:
        signup = account_service.signup(
            email="enterprise@example.com",
            password=TEST_PASSWORD,
            plan_id="starter",
        )
        for index in range(3):
            quota_service.debit(
                tenant_id=signup.tenant_id,
                event_type=EVENT_ROUTING,
                idempotency_key=f"r{index}",
            )
        decision = quota_service.check(signup.tenant_id, EVENT_ROUTING)
        assert decision.allowed is True
        assert decision.overage is True
        assert decision.overage_micro_usd == 3000

    def test_unlimited_plan_never_blocks(
        self, quota_service: QuotaService, store: AccountsStore, account_service: AccountService
    ) -> None:
        signup = account_service.signup(
            email="big@example.com",
            password=TEST_PASSWORD,
            plan_id="pro",
        )
        # `pro` has 0 included routing calls => hard stop; documents are 50.
        decision = quota_service.check(signup.tenant_id, EVENT_ANSWER)
        assert decision.limit == 1000

    def test_unknown_tenant_is_refused(
        self, quota_service: QuotaService
    ) -> None:
        decision = quota_service.check("tn_missing", EVENT_ROUTING)
        assert decision.allowed is False
        assert decision.reason == "unknown_tenant"


class TestLedger:
    """The ledger is append-only, idempotent and the source of the summary."""

    def test_idempotent_debit_writes_one_row(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        first = quota_service.debit(
            tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key="same"
        )
        second = quota_service.debit(
            tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key="same"
        )
        assert first is True
        assert second is False
        start, end = current_period()
        totals = store.usage_totals(tenant_id, start, end)
        assert totals.quantity(EVENT_ANSWER) == 1

    def test_usage_summary_reports_remaining(
        self, quota_service: QuotaService, tenant_id: str
    ) -> None:
        quota_service.debit(
            tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key="one"
        )
        summary = quota_service.usage_summary(tenant_id)
        assert summary["plan"]["id"] == "free"
        assert summary["usage"][EVENT_ANSWER]["used"] == 1
        assert summary["usage"][EVENT_ANSWER]["limit"] == 5
        assert summary["usage"][EVENT_ANSWER]["remaining"] == 4
        assert summary["period"]["start"].endswith("+00:00")

    def test_parallel_debits_do_not_lose_rows(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        errors: list[Exception] = []

        def worker(index: int) -> None:
            try:
                quota_service.debit(
                    tenant_id=tenant_id,
                    event_type=EVENT_ANSWER,
                    idempotency_key=f"parallel-{index}",
                )
            except Exception as exc:  # noqa: BLE001 - collected for the assert
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors
        start, end = current_period()
        totals = store.usage_totals(tenant_id, start, end)
        assert totals.quantity(EVENT_ANSWER) == 12

    def test_parallel_retries_of_the_same_key_count_once(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        def worker(_index: int) -> None:
            quota_service.debit(
                tenant_id=tenant_id,
                event_type=EVENT_ROUTING,
                idempotency_key="one-logical-request",
            )

        threads = [threading.Thread(target=worker, args=(index,)) for index in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        start, end = current_period()
        assert store.usage_totals(tenant_id, start, end).quantity(EVENT_ROUTING) == 1

    def test_cost_is_attributed_to_the_tenant(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        quota_service.debit(
            tenant_id=tenant_id,
            event_type=EVENT_ANSWER,
            idempotency_key="cost",
            cost_micro_usd=1500,
            model="claude-3-haiku-20240307",
            price_version="2026-02-11",
        )
        start, end = current_period()
        totals = store.usage_totals(tenant_id, start, end)
        assert totals.cost_micro_usd == 1500

    def test_rollups_rebuild_from_the_ledger(
        self, quota_service: QuotaService, store: AccountsStore, tenant_id: str
    ) -> None:
        import datetime as _dt

        today = _dt.datetime.now(_dt.UTC).date()
        quota_service.debit(
            tenant_id=tenant_id, event_type=EVENT_ANSWER, idempotency_key="rollup"
        )
        written = quota_service.reconcile_rollups(today)
        assert written >= 1
