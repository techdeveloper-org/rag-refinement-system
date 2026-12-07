"""Erasure reconciliation sweep (OAQ-2): outbox rows drain to real deletes."""

from __future__ import annotations

import datetime as _dt

import pytest
from db.models import Base, Document, ErasureOutbox, QaPair, Section
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from backend.app.productization.erasure_sweep import sweep_pending_outbox


@pytest.fixture
def session_factory(tmp_path: object) -> sessionmaker:
    engine = create_engine(f"sqlite:///{tmp_path}/sweep.db")  # type: ignore[operator]
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)


def _seed(session_factory: sessionmaker, doc_id: str, tenant_id: str) -> None:
    with session_factory() as session, session.begin():
        session.add(
            Document(
                doc_id=doc_id,
                tenant_id=tenant_id,
                title="T",
                total_pages=3,
                fallback_only=False,
                residency_region="IN",
                ingest_status="indexed",
                tombstoned_at=_dt.datetime.now(_dt.UTC),
            )
        )
        session.add(
            Section(
                section_id="sec_1",
                doc_id=doc_id,
                tenant_id=tenant_id,
                title="S",
                level=1,
                page_start=1,
                page_end=2,
                summary=None,
                pii_flags={},
            )
        )
        session.add(
            QaPair(
                qa_id="qa_1",
                doc_id=doc_id,
                tenant_id=tenant_id,
                section_id="sec_1",
                page=1,
                question="Q?",
                answer="A.",
            )
        )
        for store in ("qdrant", "postgres", "object_store"):
            session.add(
                ErasureOutbox(doc_id=doc_id, tenant_id=tenant_id, store=store)
            )


class TestSweepPendingOutbox:
    """One pass processes every claimable row and performs the deletes."""

    def test_drains_all_stores(self, session_factory: sessionmaker) -> None:
        _seed(session_factory, "doc_abc123456", "tenant_a")
        deleted: list[tuple[str, str]] = []

        def delete_vectors(doc_id: str, tenant_id: str) -> None:
            deleted.append((doc_id, tenant_id))

        processed = sweep_pending_outbox(session_factory, delete_vectors)
        assert processed == 3
        assert deleted == [("doc_abc123456", "tenant_a")]

        with session_factory() as session:
            statuses = dict(
                session.execute(
                    select(ErasureOutbox.store, ErasureOutbox.status)
                ).all()
            )
            assert set(statuses.values()) == {"done"}
            # Residual postgres rows are purged; the tombstoned document row
            # stays as the erasure record.
            assert session.execute(select(Section)).all() == []
            assert session.execute(select(QaPair)).all() == []
            assert session.execute(select(Document)).scalar_one() is not None

    def test_failed_row_marked_error_and_retried(
        self, session_factory: sessionmaker
    ) -> None:
        _seed(session_factory, "doc_abc123456", "tenant_a")
        calls: list[str] = []

        def flaky_delete(doc_id: str, tenant_id: str) -> None:
            calls.append(doc_id)
            raise RuntimeError("qdrant down")

        sweep_pending_outbox(session_factory, flaky_delete)
        with session_factory() as session:
            qdrant_row = session.execute(
                select(ErasureOutbox).where(ErasureOutbox.store == "qdrant")
            ).scalar_one()
            assert qdrant_row.status == "error"
            # The other two stores still completed.
            done = session.execute(
                select(ErasureOutbox).where(ErasureOutbox.status == "done")
            ).scalars().all()
            assert {row.store for row in done} == {"postgres", "object_store"}

        # A later pass retries the error row and completes it.
        sweep_pending_outbox(session_factory, lambda d, t: None)
        with session_factory() as session:
            qdrant_row = session.execute(
                select(ErasureOutbox).where(ErasureOutbox.store == "qdrant")
            ).scalar_one()
            assert qdrant_row.status == "done"
        assert len(calls) == 1  # the first failed attempt

    def test_empty_outbox_is_a_noop(self, session_factory: sessionmaker) -> None:
        assert sweep_pending_outbox(session_factory, lambda d, t: None) == 0

    def test_external_object_store_mode_skips_object_rows(
        self, session_factory: sessionmaker
    ) -> None:
        """ERASURE_OBJECT_STORE_MODE=external leaves object_store rows untouched."""
        _seed(session_factory, "doc_abc123456", "tenant_a")
        processed = sweep_pending_outbox(
            session_factory,
            lambda d, t: None,
            object_store_mode="external",
        )
        # qdrant + postgres processed; the object_store row stays pending for
        # the external worker that owns raw-byte deletion.
        assert processed == 2
        with session_factory() as session:
            object_row = session.execute(
                select(ErasureOutbox).where(ErasureOutbox.store == "object_store")
            ).scalar_one()
            assert object_row.status == "pending"
