"""Fixtures for the SaaS tests: a real SQLite schema, real services, fake provider.

Nothing here mocks the code under test. The account/quota/billing services run
against a genuine relational schema (SQLite, created from the ORM metadata that
mirrors migration 010), so the tests exercise the SQL, the unique constraints and
the transaction boundaries - only the *payment provider* is faked, which is the
documented test strategy for Phase 4.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from db.models import Base  # noqa: E402
from db.saas_models import Plan  # noqa: E402

from backend.app.accounts.service import AccountService  # noqa: E402
from backend.app.accounts.store import AccountsStore, set_accounts_store  # noqa: E402
from backend.app.api import accounts as accounts_api  # noqa: E402
from backend.app.api import billing as billing_api  # noqa: E402
from backend.app.billing.providers import FakeBillingProvider  # noqa: E402
from backend.app.billing.service import BillingService, set_billing_service  # noqa: E402
from backend.app.jobs.queue import JobQueue, set_job_queue  # noqa: E402
from backend.app.metering.quota import (  # noqa: E402
    QuotaService,
    set_quota_service,
)
from backend.app.security.rate_limit import RateLimiter, set_rate_limiter  # noqa: E402

TEST_JWT_SECRET = "test-secret-value-for-saas-tests-only"  # noqa: S105
TEST_API_KEY_SALT = "test-salt-value-for-saas-tests"  # noqa: S105


@pytest.fixture()
def engine(tmp_path: Path) -> Iterator[Engine]:
    """A fresh file-backed SQLite engine with every table created.

    A file (not ``:memory:``) is used so the concurrency tests get one connection
    per thread, which is what they are meant to exercise.
    """
    import db.saas_models  # noqa: F401  - registers the SaaS models

    sqlite = create_engine(
        f"sqlite:///{tmp_path / 'saas.db'}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(sqlite)
    yield sqlite
    Base.metadata.drop_all(sqlite)
    sqlite.dispose()


@pytest.fixture()
def store(engine: Engine) -> Iterator[AccountsStore]:
    """An accounts store bound to the test engine, installed process-wide."""
    accounts_store = AccountsStore(engine)
    set_accounts_store(accounts_store)
    set_job_queue(JobQueue(accounts_store))
    yield accounts_store
    set_accounts_store(None)
    set_job_queue(None)


@pytest.fixture()
def plans(store: AccountsStore, engine: Engine) -> list[Plan]:
    """Seed the plan rows the migration inserts in production."""
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)
    rows = [
        Plan(
            plan_id="free",
            display_name="Free",
            audience="personal",
            included_documents=3,
            included_storage_mb=512,
            included_routing_calls=0,
            included_answer_queries=5,
            price_minor=0,
            overage_answer_query_micro_usd=0,
            rate_limit_per_minute=20,
            sort_order=1,
        ),
        Plan(
            plan_id="pro",
            display_name="Pro",
            audience="personal",
            included_documents=50,
            included_storage_mb=5120,
            included_routing_calls=0,
            included_answer_queries=1000,
            price_minor=1200,
            rate_limit_per_minute=60,
            sort_order=2,
        ),
        Plan(
            plan_id="starter",
            display_name="Starter",
            audience="enterprise",
            included_documents=None,
            included_storage_mb=5120,
            included_routing_calls=3,
            included_answer_queries=100,
            price_minor=29900,
            overage_routing_call_micro_usd=3000,
            rate_limit_per_minute=300,
            sort_order=10,
        ),
    ]
    with session_factory() as session:
        for row in rows:
            session.merge(row)
        session.commit()
    return rows


@pytest.fixture()
def account_service(store: AccountsStore, plans: list[Plan]) -> AccountService:
    """A real account service with deterministic test secrets."""
    return AccountService(
        store,
        jwt_secret=TEST_JWT_SECRET,
        api_key_salt=TEST_API_KEY_SALT,
        issuer="https://issuer.test",
        audience="rag-refinement-api",
        email_delivery_enabled=False,
    )


@pytest.fixture()
def quota_service(store: AccountsStore) -> QuotaService:
    """A real quota service over the test store."""
    service = QuotaService(store)
    set_quota_service(service)
    return service


@pytest.fixture()
def billing_service(store: AccountsStore) -> BillingService:
    """A real billing service wired to the deterministic fake provider."""
    service = BillingService(
        store, FakeBillingProvider("fake-webhook-secret"), grace_days=7, tax_rate_bps=1800
    )
    set_billing_service(service)
    return service


@pytest.fixture()
def client(
    account_service: AccountService,
    quota_service: QuotaService,
    billing_service: BillingService,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    """A TestClient with the SaaS services installed and a fresh limiter."""
    from backend.app.main import create_app

    monkeypatch.setattr(accounts_api, "get_account_service", lambda: account_service)
    monkeypatch.setattr(accounts_api, "get_quota_service", lambda: quota_service)
    monkeypatch.setattr(billing_api, "_service", lambda: billing_service)
    monkeypatch.setattr(billing_api, "get_billing_service", lambda: billing_service)
    monkeypatch.setenv("LLM_PROVIDER", "offline")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "offline")
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("JWT_ISSUER", "https://issuer.test")
    monkeypatch.setenv("JWT_AUDIENCE", "rag-refinement-api")
    monkeypatch.setenv("API_KEY_SALT", TEST_API_KEY_SALT)
    set_rate_limiter(RateLimiter())
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
    set_rate_limiter(None)


@pytest.fixture()
def tenant(client: TestClient, account_service: AccountService) -> dict[str, str]:
    """Sign up, verify and log in one owner; returns tokens and ids."""
    signup = client.post(
        "/v1/auth/signup",
        json={
            "email": "owner@example.com",
            "password": "correct horse battery",
            "organization_name": "Acme Docs",
            "plan_id": "free",
        },
    )
    assert signup.status_code == 201, signup.text
    body = signup.json()
    verify = client.post(
        "/v1/auth/verify-email", json={"token": body["verification_token"]}
    )
    assert verify.status_code == 204, verify.text
    login = client.post(
        "/v1/auth/login",
        json={"email": "owner@example.com", "password": "correct horse battery"},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()
    return {
        "tenant_id": body["tenant_id"],
        "user_id": body["user_id"],
        "access_token": tokens["access_token"],
        "refresh_token": tokens["refresh_token"],
    }


@pytest.fixture()
def auth_headers(tenant: dict[str, str]) -> dict[str, str]:
    """Authorization headers for the signed-up tenant."""
    return {"Authorization": f"Bearer {tenant['access_token']}"}
