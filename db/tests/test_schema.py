"""Schema tests for STORY-001 - no live database required.

These tests parse the forward DDL textually and validate it against the
SQLAlchemy models, asserting the STORY-001 hard invariants: tenant_id NOT NULL
on every table (IDOR guard), section_id as the universal PK, no vector column in
PostgreSQL, the page-range CHECK, the erasure outbox (OAQ-2), DPDP residency/PII
columns, and the content_hash dedup index.

A live-DB integration test (forward-then-rollback against a real Postgres) is
included but skipped when ``DATABASE_URL`` is not set, so the suite is green
offline.
"""

from __future__ import annotations

import os
import pathlib
import re

import pytest

from db.models import (
    INGEST_STATUS_VALUES,
    Base,
    Document,
    ErasureOutbox,
    Section,
)

_MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[2] / "migrations"
_FORWARD_SQL = _MIGRATIONS_DIR / "001_documents_sections.sql"
_DOWN_SQL = _MIGRATIONS_DIR / "001_documents_sections.down.sql"

# Migrations 002-004 extend the schema introduced by 001.  Tests that validate
# schema invariants enforced by later migrations reference these paths directly.
_FORWARD_SQL_002 = _MIGRATIONS_DIR / "002_indexes_constraints.sql"
_FORWARD_SQL_003 = _MIGRATIONS_DIR / "003_erasure_outbox_fk.sql"
_FORWARD_SQL_004 = _MIGRATIONS_DIR / "004_fix_tenant_hash_partial_index.sql"
_DOWN_SQL_004 = _MIGRATIONS_DIR / "004_fix_tenant_hash_partial_index.down.sql"

# Ordered list of all forward migrations - used by the live integration test
# to apply them in dependency order.
_ALL_FORWARD_MIGRATIONS: list[pathlib.Path] = [
    _FORWARD_SQL,
    _FORWARD_SQL_002,
    _FORWARD_SQL_003,
    _FORWARD_SQL_004,
]


def _read(path: pathlib.Path) -> str:
    """Read a migration file as UTF-8 text."""
    return path.read_text(encoding="utf-8")


def _table_block(ddl: str, table: str) -> str:
    """Return the ``CREATE TABLE`` body for ``table`` from the DDL text.

    Args:
        ddl: Full forward-migration SQL.
        table: Table name to extract.

    Returns:
        The text between the opening paren and the matching close of the
        CREATE TABLE statement for ``table``.
    """
    pattern = re.compile(
        r"CREATE TABLE IF NOT EXISTS\s+" + re.escape(table) + r"\s*\((.*?)\n\);",
        re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(ddl)
    assert match is not None, f"CREATE TABLE for {table} not found in DDL"
    return match.group(1)


def test_forward_migration_file_exists() -> None:
    """All forward and rollback migration files are present (001-004)."""
    assert _FORWARD_SQL.is_file()
    assert _DOWN_SQL.is_file()
    assert _FORWARD_SQL_002.is_file(), "Migration 002 forward file must exist"
    assert _FORWARD_SQL_003.is_file(), "Migration 003 forward file must exist"
    assert _FORWARD_SQL_004.is_file(), "Migration 004 forward file must exist"


def test_every_table_has_tenant_id_not_null_in_ddl() -> None:
    """Every domain table declares ``tenant_id TEXT NOT NULL`` (IDOR guard)."""
    ddl = _read(_FORWARD_SQL)
    for table in ("documents", "sections", "erasure_outbox"):
        block = _table_block(ddl, table)
        assert re.search(
            r"tenant_id\s+TEXT\s+NOT\s+NULL", block, re.IGNORECASE
        ), f"{table} is missing tenant_id NOT NULL"


def test_every_model_has_tenant_id_not_null() -> None:
    """Every mapped table has a non-nullable ``tenant_id`` column."""
    for model in (Document, Section, ErasureOutbox):
        col = model.__table__.columns["tenant_id"]
        assert col.nullable is False, f"{model.__name__}.tenant_id must be NOT NULL"


def test_section_id_is_primary_key_and_universal() -> None:
    """``section_id`` is the single-column PK of ``sections``."""
    pk_cols = [c.name for c in Section.__table__.primary_key.columns]  # type: ignore[attr-defined]
    assert pk_cols == ["section_id"]


def test_doc_id_is_primary_key() -> None:
    """``doc_id`` is the single-column PK of ``documents``."""
    pk_cols = [c.name for c in Document.__table__.primary_key.columns]  # type: ignore[attr-defined]
    assert pk_cols == ["doc_id"]


def test_no_vector_column_in_postgres() -> None:
    """No table carries a vector/embedding column - vectors live only in Qdrant."""
    banned = {"vector", "embedding", "vectors", "embeddings"}
    for model in (Document, Section, ErasureOutbox):
        names = {c.name.lower() for c in model.__table__.columns}
        assert not (names & banned), (
            f"{model.__name__} must not store vectors in PostgreSQL"
        )
    ddl = _read(_FORWARD_SQL).lower()
    assert "vector(" not in ddl, "DDL must not declare a pgvector column"


def test_sections_fk_cascade_on_documents() -> None:
    """``sections.doc_id`` is an FK to documents with ON DELETE CASCADE."""
    fks = list(Section.__table__.columns["doc_id"].foreign_keys)
    assert len(fks) == 1
    fk = fks[0]
    assert fk.column.table.name == "documents"
    assert fk.ondelete == "CASCADE"

    ddl = _read(_FORWARD_SQL)
    assert re.search(
        r"REFERENCES\s+documents\s*\(\s*doc_id\s*\)\s+ON\s+DELETE\s+CASCADE",
        ddl,
        re.IGNORECASE,
    )


def test_page_range_check_constraint() -> None:
    """A ``page_start <= page_end`` CHECK guards section page ranges (OAQ-3)."""
    check_texts = [
        str(c.sqltext)
        for c in Section.__table__.constraints  # type: ignore[attr-defined]
        if c.__class__.__name__ == "CheckConstraint"
    ]
    assert any("page_start <= page_end" in t for t in check_texts)

    ddl = _read(_FORWARD_SQL)
    assert "page_start <= page_end" in ddl


def test_ingest_status_enum_values_match_contract() -> None:
    """``ingest_status`` enum is exactly indexed | fallback_only | ephemeral."""
    assert INGEST_STATUS_VALUES == ("indexed", "fallback_only", "ephemeral")
    ddl = _read(_FORWARD_SQL)
    assert "CREATE TYPE ingest_status AS ENUM" in ddl
    for value in INGEST_STATUS_VALUES:
        assert f"'{value}'" in ddl


def test_dpdp_residency_and_pii_columns_present() -> None:
    """DPDP residency_region + pii_flags columns exist (FR-028/FR-029)."""
    doc_cols = {c.name for c in Document.__table__.columns}
    assert "residency_region" in doc_cols
    assert "pii_flags" in doc_cols
    assert "fallback_only" in doc_cols
    sec_cols = {c.name for c in Section.__table__.columns}
    assert "pii_flags" in sec_cols


def test_erasure_outbox_supports_oaq2_cascade() -> None:
    """The erasure outbox carries the fields needed to reconcile vector cleanup."""
    cols = {c.name for c in ErasureOutbox.__table__.columns}
    assert {"doc_id", "tenant_id", "store", "status"} <= cols
    ddl = _read(_FORWARD_SQL)
    assert "CREATE TABLE IF NOT EXISTS erasure_outbox" in ddl
    assert "tombstoned_at" in ddl


def test_content_hash_index_for_idempotent_reupload() -> None:
    """A content_hash index backs idempotent re-upload dedup (OAQ-1)."""
    ddl = _read(_FORWARD_SQL)
    assert "idx_documents_content_hash" in ddl
    assert re.search(
        r"idx_documents_content_hash[\s\S]*content_hash", ddl, re.IGNORECASE
    )


def test_required_indexes_declared() -> None:
    """tenant_id, domain and (doc_id, page_start) indexes are declared."""
    ddl = _read(_FORWARD_SQL)
    for idx in (
        "idx_documents_tenant_id",
        "idx_documents_domain",
        "idx_sections_doc_id_page_start",
        "idx_sections_tenant_id",
    ):
        assert idx in ddl, f"missing index {idx}"


def test_model_columns_match_ddl_columns() -> None:
    """Each model's column set matches the columns declared in its DDL block."""
    ddl = _read(_FORWARD_SQL)
    column_line = re.compile(r"^\s{4}([a-z_]+)\s+\S", re.MULTILINE)
    for model, table in (
        (Document, "documents"),
        (Section, "sections"),
        (ErasureOutbox, "erasure_outbox"),
    ):
        block = _table_block(ddl, table)
        ddl_cols = set(column_line.findall(block))
        reserved = {
            "constraint",
            "primary",
            "references",
            "check",
            "foreign",
            "begin",
            "commit",
        }
        ddl_cols -= reserved
        model_cols = {c.name for c in model.__table__.columns}
        assert model_cols == ddl_cols, (
            f"{table}: model {sorted(model_cols)} != ddl {sorted(ddl_cols)}"
        )


STRUCTURE_STORE_TABLES = {
    "documents",
    "sections",
    "erasure_outbox",
    "api_keys",
    "qa_pairs",
    "quiz_sessions",
}
"""The six Level-1/Level-2 structure-store tables (migrations 001-009).

``api_keys`` joined in prodtest finding F1: durable hashed-at-rest enterprise API
keys replace the per-process in-memory store. ``qa_pairs`` joins with STORY-039 and
``quiz_sessions`` with STORY-042.
"""

SAAS_TABLES = {
    "plans",
    "organizations",
    "users",
    "memberships",
    "one_time_tokens",
    "refresh_tokens",
    "subscriptions",
    "billing_events",
    "billing_dead_letters",
    "invoices",
    "usage_events",
    "usage_rollups",
    "audit_log",
    "collections",
    "collection_documents",
    "ingestion_jobs",
}
"""SaaS tables added by migration 010 (tenancy, metering, billing, jobs)."""


def test_metadata_registers_every_table_the_migrations_create() -> None:
    """Metadata must contain exactly the structure store plus the SaaS tables.

    The set is asserted exactly (not as a subset) so a model added without a
    migration - or a migration whose model was forgotten - fails here.
    """
    import db.saas_models  # noqa: F401  registers the SaaS tables on the metadata

    assert set(Base.metadata.tables) == STRUCTURE_STORE_TABLES | SAAS_TABLES


def test_migration_002_declares_composite_tenant_tombstoned_index() -> None:
    """Migration 002 adds the composite tenant_id + tombstoned_at index (#120)."""
    ddl = _read(_FORWARD_SQL_002)
    assert "idx_documents_tenant_tombstoned" in ddl, (
        "Migration 002 must declare idx_documents_tenant_tombstoned"
    )
    assert re.search(
        r"idx_documents_tenant_tombstoned[\s\S]*tenant_id.*tombstoned_at",
        ddl,
        re.IGNORECASE,
    ), "idx_documents_tenant_tombstoned must cover (tenant_id, tombstoned_at)"


def test_migration_002_declares_erasure_outbox_uniqueness() -> None:
    """Migration 002 adds the UNIQUE(doc_id, store) constraint on erasure_outbox (#103)."""
    ddl = _read(_FORWARD_SQL_002)
    assert "uq_erasure_outbox_doc_store" in ddl, (
        "Migration 002 must declare uq_erasure_outbox_doc_store"
    )


def test_migration_002_declares_tenant_hash_unique_index() -> None:
    """Migration 002 adds the UNIQUE(tenant_id, content_hash) index on documents (#104)."""
    ddl = _read(_FORWARD_SQL_002)
    assert "uq_documents_tenant_hash" in ddl, (
        "Migration 002 must declare uq_documents_tenant_hash"
    )
    assert re.search(
        r"uq_documents_tenant_hash[\s\S]*content_hash\s+IS\s+NOT\s+NULL",
        ddl,
        re.IGNORECASE,
    ), (
        "uq_documents_tenant_hash in migration 002 must be a partial index "
        "on content_hash IS NOT NULL"
    )


def test_migration_003_declares_erasure_outbox_fk() -> None:
    """Migration 003 adds the FK constraint on erasure_outbox.doc_id (#74)."""
    ddl = _read(_FORWARD_SQL_003)
    assert "fk_erasure_outbox_doc_id" in ddl, (
        "Migration 003 must declare fk_erasure_outbox_doc_id"
    )
    assert re.search(
        r"REFERENCES\s+documents\s*\(\s*doc_id\s*\)",
        ddl,
        re.IGNORECASE,
    ), "Migration 003 FK must reference documents(doc_id)"


def test_migration_004_fixes_tenant_hash_partial_index() -> None:
    """Migration 004 recreates uq_documents_tenant_hash excluding tombstoned rows (#206).

    The fixed index must carry BOTH partial predicates:
      - content_hash IS NOT NULL  (excludes ephemeral rows)
      - tombstoned_at IS NULL     (excludes soft-deleted rows, fixing the bug)
    """
    ddl = _read(_FORWARD_SQL_004)
    assert "uq_documents_tenant_hash" in ddl, (
        "Migration 004 must reference uq_documents_tenant_hash"
    )
    assert re.search(
        r"tombstoned_at\s+IS\s+NULL",
        ddl,
        re.IGNORECASE,
    ), "Migration 004 partial index must exclude tombstoned rows (tombstoned_at IS NULL)"
    assert re.search(
        r"content_hash\s+IS\s+NOT\s+NULL",
        ddl,
        re.IGNORECASE,
    ), "Migration 004 partial index must still exclude NULL content_hash rows"
    # The old index must be dropped before the fixed one is created.
    assert re.search(
        r"DROP\s+INDEX\s+IF\s+EXISTS\s+uq_documents_tenant_hash",
        ddl,
        re.IGNORECASE,
    ), "Migration 004 must DROP the old uq_documents_tenant_hash before recreating it"


def test_migration_004_erasure_outbox_fk_is_cascade_in_model() -> None:
    """ErasureOutbox.doc_id FK must use CASCADE so outbox rows are cleaned up (#223)."""
    fks = list(ErasureOutbox.__table__.columns["doc_id"].foreign_keys)
    assert len(fks) == 1, "ErasureOutbox.doc_id must have exactly one FK"
    fk = fks[0]
    assert fk.ondelete == "CASCADE", (
        f"ErasureOutbox.doc_id FK must be ON DELETE CASCADE, got: {fk.ondelete!r}"
    )


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="DATABASE_URL not set; live forward+rollback migration test skipped.",
)
@pytest.mark.anyio
async def test_forward_then_rollback_restores_baseline() -> None:
    """Apply all forward migrations in order, then rollback 001; expect clean state.

    Applies migrations 001 through 004 in dependency order against a live Postgres
    instance, then runs the 001 rollback. All migrations are tested, not just 001.
    Skipped without ``DATABASE_URL`` so the suite stays offline-green.

    ``DATABASE_URL`` carries the ``postgresql+asyncpg://`` async DSN (per
    ``asyncpg`` being the project's only Postgres driver dependency), so this
    uses ``create_async_engine`` rather than the sync ``create_engine`` -
    mixing a sync engine with an async-only driver raises
    ``sqlalchemy.exc.MissingGreenlet``. Each migration script is applied via
    the raw asyncpg connection rather than ``conn.execute(text(...))``:
    SQLAlchemy's asyncpg dialect always prepares statements, and Postgres's
    extended query protocol rejects multiple commands in one prepared
    statement, which every multi-statement migration file here is.
    """
    from sqlalchemy import inspect
    from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

    async def _exec_script(conn: AsyncConnection, sql: str) -> None:
        """Run a (possibly multi-statement) SQL script via the raw driver connection."""
        raw_connection = await conn.get_raw_connection()
        driver_connection = raw_connection.driver_connection
        assert driver_connection is not None
        await driver_connection.execute(sql)

    engine = create_async_engine(os.environ["DATABASE_URL"])
    try:
        # Apply all migrations in order (001 -> 002 -> 003 -> 004).
        for migration_path in _ALL_FORWARD_MIGRATIONS:
            migration_sql = _read(migration_path)
            async with engine.begin() as conn:
                await _exec_script(conn, migration_sql)
        async with engine.connect() as conn:
            has_documents = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("documents")
            )
            has_sections = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("sections")
            )
        assert has_documents
        assert has_sections
        # Roll back 001 (which cascades to drop all dependent objects).
        down = _read(_DOWN_SQL)
        async with engine.begin() as conn:
            await _exec_script(conn, down)
        async with engine.connect() as conn:
            sections_remain = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("sections")
            )
            documents_remain = await conn.run_sync(
                lambda sync_conn: inspect(sync_conn).has_table("documents")
            )
        assert not sections_remain
        assert not documents_remain
    finally:
        await engine.dispose()
