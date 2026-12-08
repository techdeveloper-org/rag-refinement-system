"""Pipeline Q&A dataset hook (STORY-039): the generator runs after commit and
never breaks the ingest."""

from __future__ import annotations

from typing import Any

from ingestion.ids import whole_document_section_id
from ingestion.parser import Page, ParsedDocument
from ingestion.pipeline import ingest_document
from ingestion.qa_dataset import QA_POINT_KIND, OfflineQaGenerator

_LONG_TEXT = (
    "The refund policy covers digital products bought within the last 30 days. "
    "Refunds are processed to the original payment method within five business "
    "days after the request is approved in the billing portal. "
) * 3


class _FakeParser:
    """One-page PDF stand-in with enough text to ground questions."""

    def parse(self, data: bytes, password: str | None = None) -> ParsedDocument:
        return ParsedDocument(
            page_count=1,
            pages=(Page(number=1, text=_LONG_TEXT, blocks=(), image_count=0),),
            native_toc=(),
            content_hash=None,
        )


class _RecordingSectionStore:
    """Minimal in-memory SectionStore satisfying the pipeline contract."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def find_doc_id_by_hash(self, tenant_id: str, content_hash_value: str) -> str | None:
        return None

    def upsert_document_and_replace_sections(self, **kwargs: Any) -> int:
        self.calls.append("upsert")
        return len(kwargs.get("rows") or [])

    def upsert_document(self, **kwargs: Any) -> None:
        self.calls.append("upsert_doc")


class _RecordingVectorStore:
    """Records every upserted point for payload assertions."""

    def __init__(self) -> None:
        self.points: list[dict[str, Any]] = []

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        self.points.extend(points)
        return len(points)


class _RecordingQaStore:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[Any]) -> int:
        self.rows.extend(rows)
        return len(rows)


class _HashingEmbedder:
    """Offline hashing embedder (deterministic, 1536-dim via projection)."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        from ingestion.embedder import HashingEmbedder

        return HashingEmbedder().embed(texts)


def _run(qa_generator: object | None, qa_store: object | None) -> dict[str, Any]:
    return ingest_document(
        type(
            "Doc",
            (),
            {
                "data": b"%PDF-1.4 fake",
                "tenant_id": "tenant_a",
                "title": "Policy",
                "domain": None,
                "no_retention": False,
                "residency_region": "IN",
                "force_reingest": False,
            },
        )(),
        parser=_FakeParser(),
        embedder=_HashingEmbedder(),
        section_store=_RecordingSectionStore(),
        vector_store=_RecordingVectorStore(),
        qa_generator=qa_generator,  # type: ignore[arg-type]
        qa_store=qa_store,  # type: ignore[arg-type]
        qa_pairs_per_section=3,
    )


class TestPipelineQaHook:
    """The hook enriches a successful ingest with the generated dataset."""

    def test_disabled_by_default(self) -> None:
        result = _run(None, None)
        assert result["qa_pairs_generated"] == 0

    def test_offline_generator_produces_dataset(self) -> None:
        qa_store = _RecordingQaStore()
        result = _run(OfflineQaGenerator(), qa_store)
        assert result["qa_pairs_generated"] > 0
        assert len(qa_store.rows) == result["qa_pairs_generated"]
        # Fallback-only doc: pairs belong to the synthetic whole-document section.
        assert all(
            row.section_id == whole_document_section_id(result["doc_id"])
            for row in qa_store.rows
        )

    def test_qa_points_carry_kind_and_section(self) -> None:
        store = _RecordingVectorStore()
        # Run with the vector store captured.
        result = ingest_document(
            type(
                "Doc",
                (),
                {
                    "data": b"%PDF-1.4 fake",
                    "tenant_id": "tenant_a",
                    "title": "Policy",
                    "domain": None,
                    "no_retention": False,
                    "residency_region": "IN",
                    "force_reingest": False,
                },
            )(),
            parser=_FakeParser(),
            embedder=_HashingEmbedder(),
            section_store=_RecordingSectionStore(),
            vector_store=store,
            qa_generator=OfflineQaGenerator(),
            qa_store=None,
            qa_pairs_per_section=3,
        )
        qa_points = [p for p in store.points if p["payload"].get("kind") == QA_POINT_KIND]
        chunk_points = [p for p in store.points if p["payload"].get("kind") != QA_POINT_KIND]
        assert len(qa_points) == result["qa_pairs_generated"]
        assert chunk_points  # chunk points still upserted alongside
        for point in qa_points:
            payload = point["payload"]
            assert payload["section_id"] == whole_document_section_id(result["doc_id"])
            assert payload["text"].startswith("Q: ")
