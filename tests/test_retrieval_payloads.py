"""Retrieval must quote document content, never the generated quiz questions.

The vector collection holds two kinds of points: document chunks (their ``text``
is source content) and generated Q&A points (their ``text`` is the generated
QUESTION, used as a retrieval key). Before this was separated, an answer could
quote "What does the document say about X in 2." back at the reader and cite it as
evidence - the reply looked like it was citing the quiz instead of the source.
"""

from __future__ import annotations

from typing import Any

import pytest

from backend.app.adapters.retrieval import _passage_text


class TestPassageText:
    """The rule for what a retrieved point may be quoted for."""

    def test_document_chunk_text_is_used_as_is(self) -> None:
        """A chunk's text is the source and is quoted verbatim."""
        payload = {"chunk_id": "chunk_1", "text": "The rate is 0.42 USD per kilometre."}
        assert _passage_text(payload) == "The rate is 0.42 USD per kilometre."

    def test_qa_point_contributes_its_answer(self) -> None:
        """A Q&A point's question is a key, not content: only the answer is quoted."""
        payload = {
            "kind": "qa_pair",
            "text": "Q: Fill the blank from \"Travel\": The rate is _____.\nA: 0.42",
            "answer": "0.42",
        }
        assert _passage_text(payload) == "0.42"

    def test_qa_point_without_an_answer_is_not_quoted(self) -> None:
        """A malformed Q&A point contributes nothing rather than the question."""
        payload = {"kind": "qa_pair", "text": "Q: What is the rate?"}
        assert _passage_text(payload) is None

    def test_empty_payloads_are_skipped(self) -> None:
        """Points without usable text are skipped, as before."""
        assert _passage_text({}) is None
        assert _passage_text({"text": "   "}) is None
        assert _passage_text({"text": None}) is None


class _StubQdrantClient:
    """Scrolls a fixed set of points, like Qdrant would."""

    def __init__(self, points: list[dict[str, Any]]) -> None:
        """Store the points to return.

        Args:
            points: Payloads to hand back, wrapped as objects with a payload.
        """
        self._points = [type("Point", (), {"payload": payload})() for payload in points]

    def scroll(self, **_kwargs: Any) -> tuple[list[Any], None]:
        """Return every point once.

        Args:
            **_kwargs: Ignored Qdrant arguments.

        Returns:
            The points and a null offset (single page).
        """
        return self._points, None


class TestLexicalIndex:
    """The BM25 half of hybrid retrieval indexes chunks only."""

    def test_qa_points_are_excluded_from_the_lexical_index(self, monkeypatch) -> None:
        """Quiz questions must not become lexical evidence."""
        from backend.app.adapters import retrieval as retrieval_module

        retriever = retrieval_module.HybridRetriever.__new__(retrieval_module.HybridRetriever)
        client = _StubQdrantClient(
            [
                {
                    "chunk_id": "chunk_1",
                    "section_id": "sec_1",
                    "doc_id": "doc_1",
                    "page": 1,
                    "text": "The mileage rate is 0.42 USD per kilometre.",
                },
                {
                    "kind": "qa_pair",
                    "chunk_id": "qa_1",
                    "section_id": "sec_1",
                    "doc_id": "doc_1",
                    "page": 1,
                    "text": 'Q: Fill the blank from "Travel": The rate is _____.\nA: 0.42',
                    "answer": "0.42",
                },
            ]
        )
        monkeypatch.setattr(retriever, "_ensure_client", lambda: client)

        chunks = retriever._document_chunks("tenant_a", ["doc_1"])

        assert [chunk["chunk_id"] for chunk in chunks] == ["chunk_1"]


class TestStoreRetrieve:
    """The plain vector store applies the same rule."""

    def test_qa_hit_is_passed_on_as_its_answer(self) -> None:
        """A Q&A hit reaches the answer composer as the stored answer."""
        from backend.app.adapters import stores as stores_module

        class _Hit:
            payload = {
                "kind": "qa_pair",
                "chunk_id": "qa_1",
                "section_id": "sec_1",
                "doc_id": "doc_1",
                "page": 2,
                "text": "Q: What is the rate?\nA: 0.42 USD per kilometre",
                "answer": "0.42 USD per kilometre",
            }
            score = 0.9

        class _Client:
            def query_points(self, **_kwargs: Any) -> Any:
                return type("Response", (), {"points": [_Hit()]})()

        class _Embedder:
            def embed(self, texts: list[str]) -> list[list[float]]:
                return [[0.0] for _text in texts]

        store = stores_module.QdrantChunkRetriever.__new__(stores_module.QdrantChunkRetriever)
        store._embedder = _Embedder()  # type: ignore[attr-defined]
        store._ensure_client = lambda: _Client()  # type: ignore[attr-defined]
        store._scope_filter = lambda *_args: "filter"  # type: ignore[attr-defined]

        passages = store.retrieve(
            tenant_id="tenant_a",
            query="What is the rate?",
            section_ids=[],
            doc_ids=["doc_1"],
            top_k=1,
        )

        assert len(passages) == 1
        assert passages[0].text == "0.42 USD per kilometre"
        assert "What is the rate" not in passages[0].text


if __name__ == "__main__":  # pragma: no cover
    pytest.main([__file__, "-q"])
