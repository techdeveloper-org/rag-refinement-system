"""Streaming ingestion (ingest_document_stream): progress events, final event,
in-band error events."""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.adapters.ingestor import PipelineIngestor
from ingestion.parser import ParseError

pytestmark = pytest.mark.anyio


class _StubSectionStore:
    """Minimal SectionStore stand-in for the adapter contract."""

    def __init__(self, existing_doc_id: str | None = None) -> None:
        self._existing = existing_doc_id

    def find_doc_id_by_hash(self, tenant_id: str, content_hash_value: str) -> str | None:
        return self._existing


def _ingestor(ingest: Any) -> PipelineIngestor:
    return PipelineIngestor(
        parser=object(),
        embedder=object(),
        section_store=_StubSectionStore(),
        vector_store=object(),
        ingest=ingest,
    )


def _fake_ingest_ok(doc: Any, **kwargs: Any) -> dict[str, Any]:
    progress = kwargs.get("progress")
    assert progress is not None, "the streaming path must pass the observer through"
    # The pipeline's observer contract is (step, detail-dict) positional.
    progress("parse", {"page_count": 3})
    progress("toc", {"sections": 2, "fallback_only": False})
    progress("qa_dataset", {"pairs": 6})
    return {
        "doc_id": "doc_new123",
        "toc": [{"level": 1, "title": "Intro", "page_start": 1, "page_end": 3}],
        "section_rows_written": 1,
        "chunks_upserted": 4,
        "qa_pairs_generated": 6,
        "fallback_only": False,
        "total_pages": 3,
        "pre_existing": False,
        "title": "My Doc",
    }


class TestIngestDocumentStream:
    """The streaming path yields progress then exactly one terminal event."""

    async def _collect(self, ingestor: PipelineIngestor) -> list[dict[str, Any]]:
        return [
            event
            async for event in ingestor.ingest_document_stream(
                tenant_id="tenant_a",
                content=b"%PDF-1.4 fake",
                filename="x.pdf",
                title=None,
                domain=None,
                no_retention=False,
                residency_region="IN",
                ocr=False,
            )
        ]

    async def test_progress_then_final(self) -> None:
        events = await self._collect(_ingestor(_fake_ingest_ok))
        steps = [event.get("step") for event in events if event["event"] == "progress"]
        assert steps == ["parse", "toc", "qa_dataset"]
        finals = [event for event in events if event["event"] == "final"]
        assert len(finals) == 1
        outcome = finals[0]["outcome"]
        assert outcome["doc_id"] == "doc_new123"
        assert outcome["title"] == "My Doc"
        assert outcome["qa_pairs_generated"] == 6
        assert outcome["deduplicated"] is False
        assert not [event for event in events if event["event"] == "error"]

    async def test_final_event_carries_the_toc(self) -> None:
        """The streamed outcome includes the resolved TOC, like the JSON response.

        A client renders its success state from these sections. Omitting them
        made every document with a real TOC (any Word document, any structured
        PDF) report success on the server and "Upload failed" in the UI.
        """
        events = await self._collect(_ingestor(_fake_ingest_ok))
        outcome = [event for event in events if event["event"] == "final"][0]["outcome"]

        assert [entry["title"] for entry in outcome["toc"]] == ["Intro"]
        assert outcome["toc"][0]["section_id"].startswith("sec_")
        assert outcome["toc"][0]["page_start"] == 1
        assert outcome["toc"][0]["page_end"] == 3

    async def test_error_travels_in_band(self) -> None:
        def _boom(doc: Any, **kwargs: Any) -> dict[str, Any]:
            raise ParseError("structurally invalid pdf")

        events = await self._collect(_ingestor(_boom))
        errors = [event for event in events if event["event"] == "error"]
        assert len(errors) == 1
        assert errors[0]["code"] == "PARSE_ERROR"
        assert "invalid" in (errors[0]["detail"] or "").lower()
        assert not [event for event in events if event["event"] == "final"]

    async def test_dependency_unavailable_travels_in_band(self) -> None:
        from backend.app.api.interfaces import DependencyUnavailable

        def _down(doc: Any, **kwargs: Any) -> dict[str, Any]:
            raise DependencyUnavailable("structure store unreachable")

        events = await self._collect(_ingestor(_down))
        errors = [event for event in events if event["event"] == "error"]
        assert errors and errors[0]["code"] == "DEPENDENCY_UNAVAILABLE"

    async def test_unmapped_exception_travels_in_band(self) -> None:
        """ValueError/TypeError must NOT tear the stream down without an event.

        The pipeline raises bare ValueError for empty content and a bad tenant;
        the streaming path has already sent HTTP 200, so these must arrive as
        an in-band INGEST_FAILED error event instead of a torn-down connection.
        """

        def _bad(doc: Any, **kwargs: Any) -> dict[str, Any]:
            raise ValueError("Document content is empty; cannot ingest zero-byte file.")

        events = await self._collect(_ingestor(_bad))
        errors = [event for event in events if event["event"] == "error"]
        assert len(errors) == 1
        assert errors[0]["code"] == "INGEST_FAILED"
        assert "empty" in (errors[0]["detail"] or "").lower()
        assert not [event for event in events if event["event"] == "final"]
