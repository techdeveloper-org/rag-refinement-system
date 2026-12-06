"""Database-backed API-key store + env seeding (prodtest finding F1).

The in-memory ``ApiKeyStore`` left fresh deployments with zero keys: ``X-API-Key``
could never succeed and no replica could see another replica's keys. The
``DatabaseApiKeyStore`` persists salted digests in the ``api_keys`` table and
``API_KEYS`` provides the bootstrap seeding path.
"""

from __future__ import annotations

import pytest
from db.models import Base
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.security.auth import (
    DatabaseApiKeyStore,
    ApiKeyStore,
    parse_api_key_seed,
)


@pytest.fixture
def db_store(tmp_path: object) -> DatabaseApiKeyStore:
    """A DatabaseApiKeyStore over a fresh on-disk SQLite database."""
    path = getattr(tmp_path, "path") if hasattr(tmp_path, "path") else tmp_path  # type: ignore[attr-defined]
    url = f"sqlite:///{tmp_path}/keys.db"  # type: ignore[operator]
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    return DatabaseApiKeyStore("test-salt-0123456789abcdef", url)


class TestParseApiKeySeed:
    def test_empty_and_none(self) -> None:
        assert parse_api_key_seed(None) == []
        assert parse_api_key_seed("") == []
        assert parse_api_key_seed("   ") == []

    def test_valid_entries(self) -> None:
        entries = parse_api_key_seed("k1|tenant-a|ops, k2|tenant-b|ci")
        assert entries == [("k1", "tenant-a", "ops"), ("k2", "tenant-b", "ci")]

    def test_malformed_entries_skipped(self) -> None:
        entries = parse_api_key_seed("k1|tenant-a|ops,garbage,k2|tenant-b")
        assert entries == [("k1", "tenant-a", "ops")]


class TestDatabaseApiKeyStore:
    def test_seeded_store_has_no_keys(self, db_store: DatabaseApiKeyStore) -> None:
        assert db_store.resolve("anything") is None

    def test_register_then_resolve(self, db_store: DatabaseApiKeyStore) -> None:
        db_store.register("k-live-1", "tenant-a", "ops")
        record = db_store.resolve("k-live-1")
        assert record is not None
        assert record.tenant_id == "tenant-a"
        assert record.subject == "ops"
        assert record.active is True

    def test_unknown_key_resolves_none(self, db_store: DatabaseApiKeyStore) -> None:
        db_store.register("k-live-1", "tenant-a", "ops")
        assert db_store.resolve("k-live-2") is None

    def test_rotate_invalidates_old(self, db_store: DatabaseApiKeyStore) -> None:
        db_store.register("k-old", "tenant-a", "ops")
        db_store.rotate("k-old", "k-new")
        assert db_store.resolve("k-old") is None
        record = db_store.resolve("k-new")
        assert record is not None
        assert record.tenant_id == "tenant-a"

    def test_rotate_unknown_key_raises(self, db_store: DatabaseApiKeyStore) -> None:
        with pytest.raises(KeyError):
            db_store.rotate("missing", "k-new")

    def test_keys_survive_restart(self, db_store: DatabaseApiKeyStore) -> None:
        """The whole point of F1: a new process instance sees registered keys."""
        db_store.register("k-live-1", "tenant-a", "ops")
        import sqlalchemy

        url = str(db_store._engine.url)
        engine = sqlalchemy.create_engine(url)
        second = DatabaseApiKeyStore("test-salt-0123456789abcdef", url)
        engine.dispose()
        record = second.resolve("k-live-1")
        assert record is not None
        assert record.tenant_id == "tenant-a"
        assert record.subject == "ops"

    def test_plaintext_never_persisted(self, db_store: DatabaseApiKeyStore) -> None:
        """Only the salted digest may exist at rest (security contract)."""
        db_store.register("super-secret-plaintext", "tenant-a", "ops")
        import sqlalchemy

        with sqlalchemy.create_engine(str(db_store._engine.url)).connect() as conn:
            rows = conn.exec_driver_sql("SELECT key_hash, tenant_id FROM api_keys").all()
        assert rows, "row must exist"
        for key_hash, _tenant in rows:
            assert "super-secret-plaintext" not in key_hash

    def test_seed_idempotent(self, db_store: DatabaseApiKeyStore) -> None:
        entries = [("k-live-1", "tenant-a", "ops")]
        db_store.seed(entries)
        db_store.seed(entries)
        record = db_store.resolve("k-live-1")
        assert record is not None and record.tenant_id == "tenant-a"


class TestInMemorySeed:
    def test_seed_registers_entries(self) -> None:
        store = ApiKeyStore("salt-0123456789abcdef")
        store.seed([("k1", "tenant-a", "ops")])
        record = store.resolve("k1")
        assert record is not None and record.tenant_id == "tenant-a"
