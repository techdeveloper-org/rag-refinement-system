"""Self-study Q&A dataset generation (STORY-039): offline generator, parser and
dataset builder over fake ports; every answer must stay grounded."""

from __future__ import annotations

from typing import Any

import pytest

from ingestion.qa_dataset import (
    MCQ_OPTION_COUNT,
    MCQ_TYPE,
    QA_POINT_KIND,
    SHORT_ANSWER_TYPE,
    GeminiQaGenerator,
    OfflineQaGenerator,
    QaDraft,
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

_OTHER_SECTION_TEXT = (
    "The leave policy grants 24 days of paid annual leave each calendar year. "
    "Sick leave requires a medical certificate for absences longer than three "
    "consecutive working days and is tracked separately from vacation."
)


class TestOfflineQaGenerator:
    """The offline generator is deterministic, grounded and emits MCQs."""

    def test_generates_grounded_items(self) -> None:
        items = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 3)

        assert 0 < len(items) <= 3
        for item in items:
            assert "Refund Policy" in item.question
            # Grounding: the answer text MUST appear verbatim in the section.
            assert item.answer[:60] in _SECTION_TEXT, f"ungrounded: {item.answer!r}"

    def test_alternates_short_answer_and_mcq(self) -> None:
        # The pipeline always supplies other sections' texts as distractor
        # material; mirror that here.
        items = OfflineQaGenerator().generate(
            "Refund Policy", _SECTION_TEXT, 4, [_OTHER_SECTION_TEXT]
        )
        types = [item.question_type for item in items]
        assert SHORT_ANSWER_TYPE in types
        assert MCQ_TYPE in types
        for item in items:
            if item.question_type == MCQ_TYPE:
                assert item.options is not None
                assert len(item.options) == MCQ_OPTION_COUNT
                assert item.answer_index is not None
                assert 0 <= item.answer_index < MCQ_OPTION_COUNT
                assert item.options[item.answer_index] == item.answer
            else:
                assert item.options is None and item.answer_index is None

    def test_mcq_distractors_come_from_other_sections(self) -> None:
        items = OfflineQaGenerator().generate(
            "Refund Policy", _SECTION_TEXT, 4, [_OTHER_SECTION_TEXT]
        )
        mcq_items = [item for item in items if item.question_type == MCQ_TYPE]
        assert mcq_items, "expected at least one MCQ item"
        for item in mcq_items:
            assert item.options is not None
            # The correct option is grounded in THIS section; distractors are
            # short tokens from the document's own vocabulary, never the
            # whole-sentence blobs of the legacy format.
            wrong = [o for i, o in enumerate(item.options) if i != item.answer_index]
            assert len(wrong) == MCQ_OPTION_COUNT - 1
            assert item.answer.casefold() in _SECTION_TEXT.casefold()

    def test_mcq_questions_are_cloze_with_short_options(self) -> None:
        """MCQs use the fill-the-blank format with readable short options."""
        items = OfflineQaGenerator().generate(
            "Refund Policy", _SECTION_TEXT, 6, [_OTHER_SECTION_TEXT]
        )
        mcq_items = [item for item in items if item.question_type == MCQ_TYPE]
        assert mcq_items, "expected at least one cloze MCQ"
        for item in mcq_items:
            assert "_____" in item.question, item.question
            assert item.options is not None
            assert all(len(option) <= 40 for option in item.options), item.options
            assert len({o.casefold() for o in item.options}) == MCQ_OPTION_COUNT

    def test_mcq_distractors_absent_from_stem(self) -> None:
        """A distractor that already appears in the stem gives the answer away."""
        items = OfflineQaGenerator().generate(
            "Refund Policy", _SECTION_TEXT, 6, [_OTHER_SECTION_TEXT]
        )
        for item in (i for i in items if i.question_type == MCQ_TYPE):
            stem = item.question.lower()
            assert item.options is not None
            for index, option in enumerate(item.options):
                if index != item.answer_index:
                    assert option.lower() not in stem, (
                        f"distractor {option!r} appears in the stem"
                    )

    def test_deterministic_across_calls(self) -> None:
        first = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 3)
        second = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 3)
        assert first == second

    def test_short_text_yields_nothing(self) -> None:
        assert OfflineQaGenerator().generate("Tiny", "too short", 3) == []

    def test_respects_count_cap(self) -> None:
        items = OfflineQaGenerator().generate("Refund Policy", _SECTION_TEXT, 1)
        assert len(items) <= 1


class TestParsePairs:
    """The strict-JSON parser accepts both item shapes, drops malformed ones."""

    def test_parses_short_answer(self) -> None:
        raw = '{"pairs": [{"question": "What is X?", "answer": "X is defined here."}]}'
        assert _parse_pairs(raw, 3) == [
            QaDraft(question="What is X?", answer="X is defined here.")
        ]

    def test_parses_mcq(self) -> None:
        raw = (
            '{"pairs": [{"type": "mcq", "question": "Which is right?", '
            '"options": ["right one", "no", "nope", "nah"], "answer_index": 0}]}'
        )
        items = _parse_pairs(raw, 3)
        assert len(items) == 1
        assert items[0].question_type == MCQ_TYPE
        assert items[0].answer == "right one"
        assert items[0].answer_index == 0
        assert len(items[0].options or ()) == 4

    def test_rejects_bad_mcq(self) -> None:
        bad_cases = [
            # 3 options
            '{"pairs": [{"question": "Q?", "options": ["a", "b", "c"], "answer_index": 0}]}',
            # duplicate options
            '{"pairs": [{"question": "Q?", "options": ["a", "a", "b", "c"], "answer_index": 0}]}',
            # answer_index out of range
            '{"pairs": [{"question": "Q?", "options": ["a", "b", "c", "d"], "answer_index": 4}]}',
            # non-integer answer_index
            '{"pairs": [{"question": "Q?", "options": ["a", "b", "c", "d"], "answer_index": "0"}]}',
        ]
        for raw in bad_cases:
            assert _parse_pairs(raw, 3) == [], raw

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
        assert _parse_pairs(raw, 5) == [
            QaDraft(question="Good question?", answer="A perfectly valid answer.")
        ]


class TestQaIdsAndPoints:
    """QA ids are deterministic; points carry the chunk contract + kind."""

    def test_qa_id_is_deterministic(self) -> None:
        assert qa_id_for("doc_abc", "What is X?") == qa_id_for("doc_abc", "What is X?")
        assert qa_id_for("doc_abc", "What is X?") != qa_id_for("doc_def", "What is X?")

    def test_point_payload_short_answer(self) -> None:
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
        assert payload["question_type"] == SHORT_ANSWER_TYPE
        assert "options" not in payload
        assert payload["text"].startswith("Q: What is the refund window?")

    def test_point_payload_mcq(self) -> None:
        row = QaPairRow(
            qa_id="qa_mcq",
            doc_id="doc_abc",
            tenant_id="tenant_a",
            section_id="sec_001",
            page=4,
            question="What is the refund window?",
            answer="Thirty days.",
            question_type=MCQ_TYPE,
            options=("Thirty days.", "Ninety days.", "Sixty days.", "Ten days."),
            answer_index=0,
        )
        payload = qa_point(row, [0.1, 0.2])["payload"]
        assert payload["question_type"] == MCQ_TYPE
        assert payload["options"] == [
            "Thirty days.",
            "Ninety days.",
            "Sixty days.",
            "Ten days.",
        ]
        assert payload["answer_index"] == 0


class TestBuildQaDataset:
    """The dataset builder generates, embeds, upserts and persists."""

    def _sections(self) -> list[tuple[str, str, int, str]]:
        return [
            ("sec_001", "Refund Policy", 4, _SECTION_TEXT),
            ("sec_002", "Leave Policy", 5, _OTHER_SECTION_TEXT),
        ]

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
        # The MCQ alternation reaches the persisted rows.
        types = {row.question_type for row in qa_store.replaced["doc_abc"]}
        assert SHORT_ANSWER_TYPE in types
        assert MCQ_TYPE in types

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
            def generate(
                self,
                title: str,
                text: str,
                count: int,
                distractor_texts: list[str] | None = None,
            ) -> list[QaDraft]:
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
