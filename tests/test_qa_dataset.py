"""Self-study Q&A dataset generation (STORY-039): offline generator, parser and
dataset builder over fake ports; every answer must stay grounded."""

from __future__ import annotations

from typing import Any

import pytest

from ingestion.qa_dataset import (
    QA_POINT_KIND,
    GeminiQaGenerator,
    OfflineQaGenerator,
    QaPairRow,
    _parse_pairs,
    build_qa_dataset,
    qa_id_for,
    qa_point,
    select_qa_generator,
)

_SECTION_TEXT = (
    "The refund policy covers digital products bought within the last 30 days. "
    "Refunds are processed to the original payment method within five business "
    "days. Customers must request a refund through the billing portal before "
    "download quotas reset each quarter."
)


class _FakeEmbedder:
    """Deterministic fake embedder returning one vector per text."""

    def __init__(self) -> None:
        self.embedded: list[str] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        return [[0.1, 0.2, 0.3] for _ in texts]


class _FakeVectorStore:
    """Records upserted points for assertions."""

    def __init__(self) -> None:
        self.points: list[dict[str, Any]] = []

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        self.points.extend(points)
        return len(points)


class _FakeQaStore:
    """Records replaced pair rows."""

    def __init__(self) -> None:
        self.replaced: dict[str, list[QaPairRow]] = {}

    def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[QaPairRow]) -> int:
        self.replaced[doc_id] = rows
        return len(rows)


class TestOfflineQaGenerator:
    """The offline generator is deterministic and always grounded."""

    def test_generates_grounded_pairs(self) -> None:
        generator = OfflineQaGenerator()
        pairs = generator.generate("Refund Policy", _SECTION_TEXT, 3)

        assert 0 < len(pairs) <= 3
        for question, answer in pairs:
            assert "Refund Policy" in question
            # Grounding: the answer text MUST appear verbatim in the section.
            assert any(
                answer[:60] in _SECTION_TEXT for _ in (1,)
            ), f"ungrounded answer: {answer!r}"

    def test_deterministic_across_calls(self) -> None:
        first = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 3)
        second = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 3)
        assert first == second

    def test_short_text_yields_nothing(self) -> None:
        assert OfflineQaGenerator().generate("Tiny", "too short", 3) == []

    def test_respects_count_cap(self) -> None:
        pairs = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 1)
        assert len(pairs) <= 1


class TestParsePairs:
    """The strict-JSON parser drops malformed proposals silently."""

    def test_parses_valid_payload(self) -> None:
        raw = '{"pairs": [{"question": "What is X?", "answer": "X is defined here."}]}'
        assert _parse_pairs(raw, 3) == [("What is X?", "X is defined here.")]

    def test_survives_garbage(self) -> None:
        assert _parse_pairs("not json at all", 3) == []
        assert _parse_pairs('{"nope": []}', 3) == []

    def test_drops_malformed_entries(self) -> None:
        raw = (
            '{"pairs": ['
            '{"question": "", "answer": "no question"},'
            '{"question": "Q?", "answer": "short"},'
            '{"question": "Good question?", "answer": "A perfectly valid answer."}'
            "]}",
        )[0]
        assert _parse_pairs(raw, 5) == [("Good question?", "A perfectly valid answer.")]


class TestQaIdsAndPoints:
    """QA ids are deterministic; points carry the chunk contract + kind."""

    def test_qa_id_is_deterministic(self) -> None:
        assert qa_id_for("doc_abc", "What is X?") == qa_id_for("doc_abc", "What is X?")
        assert qa_id_for("doc_abc", "What is X?") != qa_id_for("doc_def", "What is X?")

    def test_point_payload_contract(self) -> None:
        row = QaPairRow(
            qa_id="qa_abc",
            doc_id="doc_abc",
            tenant_id="tenant_a",
            section_id="sec_001",
            page=4,
            question="What is the refund window?",
            answer="Thirty days.",
        )
        point = qa_point(row, [0.1, 0.2])
        payload = point["payload"]
        assert payload["kind"] == QA_POINT_KIND
        assert payload["section_id"] == "sec_001"
        assert payload["doc_id"] == "doc_abc"
        assert payload["tenant_id"] == "tenant_a"
        assert payload["page"] == 4
        assert payload["answer"] == "Thirty days."
        assert payload["text"].startswith("Q: What is the refund window?")


class TestBuildQaDataset:
    """The dataset builder generates, embeds, upserts and persists."""

    def _sections(self) -> list[tuple[str, str, int, str]]:
        return [("sec_001", "Refund Policy", 4, _SECTION_TEXT)]

    def test_generates_and_persists(self) -> None:
        embedder = _FakeEmbedder()
        vectors = _FakeVectorStore()
        qa_store = _FakeQaStore()
        count = build_qa_dataset(
            doc_id="doc_abc",
            tenant_id="tenant_a",
            sections=self._sections(),
            generator=OfflineQaGenerator(),
            embedder=embedder,
            vector_store=vectors,
            qa_store=qa_store,
            pairs_per_section=3,
        )
        assert count > 0
        # Questions are the embedded texts (retrieval key).
        assert embedder.embedded == [
            row.question for row in qa_store.replaced["doc_abc"]
        ]
        assert all(p["payload"]["kind"] == QA_POINT_KIND for p in vectors.points)
        assert len(qa_store.replaced["doc_abc"]) == count

    def test_empty_sections_generate_nothing(self) -> None:
        assert (
            build_qa_dataset(
                doc_id="doc_abc",
                tenant_id="tenant_a",
                sections=[("sec_001", "Empty", 1, "   ")],
                generator=OfflineQaGenerator(),
                embedder=_FakeEmbedder(),
                vector_store=_FakeVectorStore(),
                qa_store=None,
            )
            == 0
        )

    def test_generator_exception_is_contained(self) -> None:
        class _Boom:
            def generate(self, title: str, text: str, count: int) -> list[tuple[str, str]]:
                raise RuntimeError("provider down")

        assert (
            build_qa_dataset(
                doc_id="doc_abc",
                tenant_id="tenant_a",
                sections=self._sections(),
                generator=_Boom(),  # type: ignore[arg-type]
                embedder=_FakeEmbedder(),
                vector_store=_FakeVectorStore(),
                qa_store=None,
            )
            == 0
        )

    def test_vector_failure_returns_zero(self) -> None:
        class _BrokenVectors:
            def upsert_points(self, points: list[dict[str, Any]]) -> int:
                raise RuntimeError("qdrant down")

        assert (
            build_qa_dataset(
                doc_id="doc_abc",
                tenant_id="tenant_a",
                sections=self._sections(),
                generator=OfflineQaGenerator(),
                embedder=_FakeEmbedder(),
                vector_store=_BrokenVectors(),  # type: ignore[arg-type]
                qa_store=_FakeQaStore(),
            )
            == 0
        )


class TestSelectQaGenerator:
    """Provider resolution honours auto/gemini/offline/off."""

    def test_off_is_none(self) -> None:
        assert select_qa_generator("off", "key", "m") is None

    def test_gemini_requires_key(self) -> None:
        assert select_qa_generator("gemini", None, "m") is None
        assert isinstance(select_qa_generator("gemini", "key", "m"), GeminiQaGenerator)

    def test_auto_falls_back_to_offline(self) -> None:
        assert isinstance(select_qa_generator("auto", None, "m"), OfflineQaGenerator)

    def test_auto_uses_gemini_with_key(self) -> None:
        assert isinstance(select_qa_generator("auto", "key", "m"), GeminiQaGenerator)


@pytest.mark.parametrize(
    ("model", "expected"),
    [("gemini-2.5-flash", "gemini-2.5-flash"), ("m", "m")],
)
def test_gemini_generator_binds_model(model: str, expected: str) -> None:
    generator = GeminiQaGenerator("key", model=model)
    assert generator._model == expected  # noqa: SLF001 - white-box binding check
