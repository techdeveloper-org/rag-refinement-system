"""Post-erasure re-ingest regression (prodtest finding F2).

A DPDP erasure tombstones the document row and the tombstone must never be
resurrected. Before the fix, re-uploading the identical file mapped to the same
content-hash-derived ``doc_id`` and dead-ended in a permanent 409
DOCUMENT_CONFLICT. The fix advances the id to the next generation
(``doc_<digest>g<n>``) so the user can always re-ingest their own content.
"""

from __future__ import annotations

import re

import pytest
from db.models import Base, Document
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.adapters.stores import SqlAlchemySectionStore
from ingestion.ids import doc_id_for

_DOC_PATTERN = re.compile(r"^doc_[A-Za-z0-9]{6,}$")


class TestGenerationIds:
    """``doc_id_for`` generation suffix semantics."""

    def test_generation_zero_is_the_bare_digest(self) -> None:
        base = doc_id_for("tenant-a", "hash")
        assert doc_id_for("tenant-a", "hash", 0) == base

    def test_generation_suffix_is_deterministic(self) -> None:
        first = doc_id_for("tenant-a", "hash", 1)
        assert first == doc_id_for("tenant-a", "hash", 1)
        assert first != doc_id_for("tenant-a", "hash")
        assert first.startswith(doc_id_for("tenant-a", "hash"))

    def test_generations_do_not_collide(self) -> None:
        ids = {doc_id_for("tenant-a", "hash", g) for g in range(1, 6)}
        assert len(ids) == 5

    def test_ids_still_match_document_schema_pattern(self) -> None:
        assert _DOC_PATTERN.match(doc_id_for("tenant-a", "hash"))
        for generation in (1, 2, 17):
            assert _DOC_PATTERN.match(doc_id_for("tenant-a", "hash", generation))

    def test_different_tenants_never_collide_with_suffix(self) -> None:
        assert doc_id_for("tenant-a", "hash", 1) != doc_id_for("tenant-b", "hash", 1)


@pytest.fixture
def sync_store() -> SqlAlchemySectionStore:
    """A sync SQLAlchemy section store over a fresh in-memory SQLite database."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    return SqlAlchemySectionStore(sessionmaker(engine, expire_on_commit=False))


def _insert_doc(
    store: SqlAlchemySectionStore,
    doc_id: str,
    tenant: str,
    content_hash: str,
    *,
    tombstoned: bool,
) -> None:
    """Seed one document row directly (live or tombstoned)."""
    import datetime as dt

    session_factory = store._session_factory
    with session_factory() as session, session.begin():
        session.add(
            Document(
                doc_id=doc_id,
                tenant_id=tenant,
                total_pages=3,
                content_hash=content_hash,
                ingest_status="complete",
                tombstoned_at=dt.datetime.now(dt.UTC) if tombstoned else None,
            )
        )


class TestErasureGeneration:
    """``erasure_generation`` counts tombstoned generations only."""

    def test_never_ingested_reports_zero(self, sync_store: SqlAlchemySectionStore) -> None:
        assert sync_store.erasure_generation("tenant-a", "hash") == 0

    def test_live_document_reports_zero(
        self, sync_store: SqlAlchemySectionStore
    ) -> None:
        _insert_doc(sync_store, "doc_live1", "tenant-a", "hash", tombstoned=False)
        assert sync_store.erasure_generation("tenant-a", "hash") == 0

    def test_one_tombstone_reports_one(self, sync_store: SqlAlchemySectionStore) -> None:
        _insert_doc(sync_store, "doc_dead1", "tenant-a", "hash", tombstoned=True)
        assert sync_store.erasure_generation("tenant-a", "hash") == 1

    def test_each_cycle_advances_the_generation(
        self, sync_store: SqlAlchemySectionStore
    ) -> None:
        _insert_doc(sync_store, "doc_dead1", "tenant-a", "hash", tombstoned=True)
        _insert_doc(
            sync_store, doc_id_for("tenant-a", "hash", 1), "tenant-a", "hash", tombstoned=True
        )
        _insert_doc(
            sync_store, doc_id_for("tenant-a", "hash", 2), "tenant-a", "hash", tombstoned=True
        )
        assert sync_store.erasure_generation("tenant-a", "hash") == 3

    def test_generation_scoped_to_tenant_and_hash(
        self, sync_store: SqlAlchemySectionStore
    ) -> None:
        _insert_doc(sync_store, "doc_other", "tenant-b", "hash", tombstoned=True)
        _insert_doc(sync_store, "doc_other2", "tenant-a", "other-hash", tombstoned=True)
        assert sync_store.erasure_generation("tenant-a", "hash") == 0

    def test_hash_unique_index_allows_generation_ids(
        self, sync_store: SqlAlchemySectionStore
    ) -> None:
        """Generation ids let the same content hash exist as separate rows."""
        _insert_doc(sync_store, doc_id_for("tenant-a", "hash"), "tenant-a", "hash", tombstoned=True)
        _insert_doc(
            sync_store, doc_id_for("tenant-a", "hash", 1), "tenant-a", "hash", tombstoned=False
        )
        assert sync_store.erasure_generation("tenant-a", "hash") == 1
