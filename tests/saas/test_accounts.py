"""Self-serve identity: signup, verification, login, rotation, lockout, keys, isolation."""

from __future__ import annotations

import datetime as _dt

from fastapi.testclient import TestClient
from tests.saas.conftest import TEST_JWT_SECRET

from backend.app.accounts import identity
from backend.app.accounts.service import AccountService


class TestSignup:
    """Signup must create a tenant, an owner and a verification token."""

    def test_signup_creates_owner_and_tenant(self, client: TestClient) -> None:
        response = client.post(
            "/v1/auth/signup",
            json={
                "email": "new@example.com",
                "password": "a-very-long-password",
                "organization_name": "New Co",
            },
        )
        assert response.status_code == 201
        body = response.json()
        assert body["tenant_id"].startswith("tn_")
        assert body["user_id"].startswith("usr_")
        assert body["verification_token"]

    def test_signup_rejects_short_password(self, client: TestClient) -> None:
        response = client.post(
            "/v1/auth/signup",
            json={"email": "short@example.com", "password": "short"},
        )
        assert response.status_code == 422

    def test_signup_rejects_duplicate_email(self, client: TestClient) -> None:
        payload = {"email": "dup@example.com", "password": "a-very-long-password"}
        assert client.post("/v1/auth/signup", json=payload).status_code == 201
        second = client.post("/v1/auth/signup", json=payload)
        assert second.status_code == 409
        assert second.json()["code"] == "EMAIL_TAKEN"

    def test_signup_never_returns_the_password_hash(self, client: TestClient) -> None:
        response = client.post(
            "/v1/auth/signup",
            json={"email": "hash@example.com", "password": "a-very-long-password"},
        )
        assert "argon2" not in response.text
        assert "password_hash" not in response.text

    def test_verification_token_is_single_use(self, client: TestClient) -> None:
        signup = client.post(
            "/v1/auth/signup",
            json={"email": "once@example.com", "password": "a-very-long-password"},
        ).json()
        token = signup["verification_token"]
        assert client.post("/v1/auth/verify-email", json={"token": token}).status_code == 204
        again = client.post("/v1/auth/verify-email", json={"token": token})
        assert again.status_code == 400
        assert again.json()["code"] == "INVALID_TOKEN"


class TestLogin:
    """Login, lockout and token rotation."""

    def test_login_returns_tokens_and_me_works(
        self, client: TestClient, tenant: dict[str, str], auth_headers: dict[str, str]
    ) -> None:
        me = client.get("/v1/auth/me", headers=auth_headers)
        assert me.status_code == 200
        body = me.json()
        assert body["user_id"] == tenant["user_id"]
        assert body["email_verified"] is True
        assert body["role"] == "owner"
        assert body["organization"]["plan_id"] == "free"

    def test_wrong_password_is_401_and_does_not_reveal_existence(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        known = client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "wrong-password-123"},
        )
        unknown = client.post(
            "/v1/auth/login",
            json={"email": "nobody@example.com", "password": "wrong-password-123"},
        )
        assert known.status_code == unknown.status_code == 401
        assert known.json()["detail"] == unknown.json()["detail"]

    def test_account_locks_after_repeated_failures(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        for _ in range(identity.LOCKOUT_THRESHOLD):
            client.post(
                "/v1/auth/login",
                json={"email": "owner@example.com", "password": "definitely-wrong-1"},
            )
        locked = client.post(
            "/v1/auth/login",
            json={"email": "owner@example.com", "password": "correct horse battery"},
        )
        assert locked.status_code == 423
        assert locked.json()["code"] == "ACCOUNT_LOCKED"

    def test_refresh_rotates_and_reuse_revokes_the_family(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        first = client.post(
            "/v1/auth/refresh", json={"refresh_token": tenant["refresh_token"]}
        )
        assert first.status_code == 200, first.text
        rotated = first.json()["refresh_token"]
        assert rotated != tenant["refresh_token"]
        reuse = client.post(
            "/v1/auth/refresh", json={"refresh_token": tenant["refresh_token"]}
        )
        assert reuse.status_code == 401
        assert reuse.json()["code"] == "TOKEN_REUSED"
        # The whole family is revoked, including the token issued a moment ago.
        descendant = client.post("/v1/auth/refresh", json={"refresh_token": rotated})
        assert descendant.status_code == 401

    def test_expired_access_token_is_rejected(
        self, client: TestClient, tenant: dict[str, str]
    ) -> None:
        expired = identity.mint_access_token(
            tenant_id=tenant["tenant_id"],
            user_id=tenant["user_id"],
            role="owner",
            secret=TEST_JWT_SECRET,  # noqa: S106 - test constant, not a credential
            issuer="https://issuer.test",
            audience="rag-refinement-api",
            now=_dt.datetime.now(_dt.UTC) - _dt.timedelta(hours=2),
            ttl=_dt.timedelta(minutes=1),
        )
        response = client.get(
            "/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}
        )
        assert response.status_code == 401

    def test_password_reset_flow(
        self, client: TestClient, account_service: AccountService
    ) -> None:
        client.post(
            "/v1/auth/signup",
            json={"email": "reset@example.com", "password": "a-very-long-password"},
        )
        reset = client.post(
            "/v1/auth/password-reset", json={"email": "reset@example.com"}
        )
        assert reset.status_code == 202
        token = reset.json()["reset_token"]
        confirm = client.post(
            "/v1/auth/password-reset/confirm",
            json={"token": token, "new_password": "another-long-password"},
        )
        assert confirm.status_code == 204
        assert (
            client.post(
                "/v1/auth/login",
                json={"email": "reset@example.com", "password": "another-long-password"},
            ).status_code
            == 200
        )

    def test_password_reset_does_not_reveal_unknown_accounts(
        self, client: TestClient
    ) -> None:
        response = client.post(
            "/v1/auth/password-reset", json={"email": "ghost@example.com"}
        )
        assert response.status_code == 202
        assert "reset_token" not in response.json()


class TestApiKeys:
    """API key lifecycle and the plaintext-shown-once rule."""

    def test_create_list_revoke(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        created = client.post(
            "/v1/api-keys", json={"name": "ci", "scopes": ["route"]}, headers=auth_headers
        )
        assert created.status_code == 201, created.text
        body = created.json()
        plaintext = body["api_key"]
        assert plaintext.startswith("rk_live_")
        assert body["key"]["prefix"] in plaintext
        assert "warning" in body

        listed = client.get("/v1/api-keys", headers=auth_headers)
        assert listed.status_code == 200
        keys = listed.json()
        assert len(keys) == 1
        assert "api_key" not in keys[0]
        assert "key_hash" not in str(keys[0])

        revoked = client.delete(
            f"/v1/api-keys/{body['key']['key_id']}", headers=auth_headers
        )
        assert revoked.status_code == 204
        after = client.get("/v1/api-keys", headers=auth_headers).json()
        assert after[0]["active"] is False
        assert after[0]["revoked_at"] is not None

    def test_plaintext_key_is_never_listed(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        created = client.post(
            "/v1/api-keys", json={"name": "once"}, headers=auth_headers
        ).json()
        listed = client.get("/v1/api-keys", headers=auth_headers).text
        assert created["api_key"].split("_")[-1] not in listed

    def test_unsupported_scope_is_rejected(
        self, client: TestClient, auth_headers: dict[str, str]
    ) -> None:
        response = client.post(
            "/v1/api-keys", json={"name": "bad", "scopes": ["root"]}, headers=auth_headers
        )
        assert response.status_code == 422
        assert response.json()["code"] == "INVALID_SCOPE"

    def test_missing_token_is_401(self, client: TestClient) -> None:
        assert client.get("/v1/api-keys").status_code == 401
        problem = client.get("/v1/api-keys")
        assert problem.headers["content-type"].startswith("application/problem+json")
