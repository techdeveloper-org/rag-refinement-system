"""Database-backed Q&A pair store (STORY-039): replace, count and list."""

from __future__ import annotations

import pytest
from db.models import Base
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.adapters.stores import SqlAlchemySectionStore
from backend.app.api.interfaces import DependencyUnavailable
from ingestion.qa_dataset import QaPairRow


@pytest.fixture
def store(tmp_path: object) -> SqlAlchemySectionStore:
    """A SqlAlchemySectionStore over a fresh on-disk SQLite database."""
    engine = create_engine(f"sqlite:///{tmp_path}/qa.db")  # type: ignore[operator]
    Base.metadata.create_all(engine)
    return SqlAlchemySectionStore(sessionmaker(engine, expire_on_commit=False))


def _row(qa_id: str, page: int = 1) -> QaPairRow:
    return QaPairRow(
        qa_id=qa_id,
        doc_id="doc_abc123",
        tenant_id="tenant_a",
        section_id="sec_001",
        page=page,
        question=f"Question {qa_id}?",
        answer=f"Answer {qa_id}.",
    )


class TestReplaceQaPairs:
    """replace_qa_pairs is a per-document idempotent replace."""

    def test_insert_and_replace(self, store: SqlAlchemySectionStore) -> None:
        two = [_row("qa_1"), _row("qa_2", 2)]
        assert store.replace_qa_pairs("tenant_a", "doc_abc123", two) == 2
        # Second generation replaces the first set entirely.
        assert store.replace_qa_pairs("tenant_a", "doc_abc123", [_row("qa_3")]) == 1
        rows = store.list_qa_pairs("tenant_a", "doc_abc123")
        assert [row.qa_id for row in rows] == ["qa_3"]

    def test_tenant_isolation(self, store: SqlAlchemySectionStore) -> None:
        store.replace_qa_pairs("tenant_a", "doc_abc123", [_row("qa_1")])
        assert store.list_qa_pairs("tenant_b", "doc_abc123") == []
        assert store.qa_pair_counts("tenant_b", ["doc_abc123"]) == {}

    def test_empty_replace_clears(self, store: SqlAlchemySectionStore) -> None:
        store.replace_qa_pairs("tenant_a", "doc_abc123", [_row("qa_1")])
        store.replace_qa_pairs("tenant_a", "doc_abc123", [])
        # Grouped counts only cover docs WITH rows; absent ids mean zero.
        assert store.qa_pair_counts("tenant_a", ["doc_abc123"]) == {}


class TestCountsAndListing:
    """Counts are grouped per doc; listing is ordered and paginated."""

    def test_counts_multiple_docs(self, store: SqlAlchemySectionStore) -> None:
        store.replace_qa_pairs("tenant_a", "doc_abc123", [_row("qa_1"), _row("qa_2")])
        store.replace_qa_pairs("tenant_a", "doc_def456", [_row("qa_3")])
        counts = store.qa_pair_counts("tenant_a", ["doc_abc123", "doc_def456", "doc_xxx"])
        assert counts == {"doc_abc123": 2, "doc_def456": 1}

    def test_list_ordered_by_page(self, store: SqlAlchemySectionStore) -> None:
        store.replace_qa_pairs(
            "tenant_a", "doc_abc123", [_row("qa_2", 5), _row("qa_1", 2)]
        )
        rows = store.list_qa_pairs("tenant_a", "doc_abc123")
        assert [row.page for row in rows] == [2, 5]

    def test_list_pagination(self, store: SqlAlchemySectionStore) -> None:
        store.replace_qa_pairs(
            "tenant_a",
            "doc_abc123",
            [_row(f"qa_{i}", i) for i in range(1, 6)],
        )
        page = store.list_qa_pairs("tenant_a", "doc_abc123", limit=2, offset=2)
        assert [row.page for row in page] == [3, 4]

    def test_unreachable_store_raises_dependency_unavailable(self) -> None:
        """A session against a missing table surfaces as DependencyUnavailable."""
        engine = create_engine("sqlite://")
        # NO create_all: the qa_pairs table does not exist on this engine.
        broken = SqlAlchemySectionStore(sessionmaker(engine, expire_on_commit=False))
        with pytest.raises(DependencyUnavailable):
            broken.replace_qa_pairs("tenant_a", "doc_abc123", [_row("qa_1")])


class TestQaRoundtripWithDocuments:
    """Pairs survive alongside documents and are keyed by doc + tenant."""

    def test_roundtrip_fields(self, store: SqlAlchemySectionStore) -> None:
        original = QaPairRow(
            qa_id="qa_rt1",
            doc_id="doc_rt1234",
            tenant_id="tenant_a",
            section_id="sec_009",
            page=7,
            question="What is the notice period?",
            answer="Thirty days written notice.",
        )
        store.replace_qa_pairs("tenant_a", "doc_rt1234", [original])
        loaded = store.list_qa_pairs("tenant_a", "doc_rt1234")[0]
        assert loaded == original
