"""Endpoint tests for the quiz sessions (STORY-042).

Covers the server-side grading contract: the quiz-start payload never carries
answers, grading reveals them once, sessions grade exactly once, and every
lookup is tenant-scoped (cross-tenant probes resolve as not-found).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.app.api.dependencies import (
    get_qa_pair_store,
    get_quiz_session_store,
)
from backend.app.main import create_app
from ingestion.qa_dataset import QaPairRow
from tests.conftest import TENANT_A, TENANT_B, make_jwt

_DOC = "doc_abc123"


class FakeQaPairs:
    """In-memory Q&A pair store with a mixed short_answer/mcq dataset."""

    def __init__(self) -> None:
        self.rows: dict[str, list[QaPairRow]] = {}

    def add_mcq(
        self, doc_id: str, qa_id: str, options: list[str], answer_index: int, page: int = 1
    ) -> None:
        self.rows.setdefault(doc_id, []).append(
            QaPairRow(
                qa_id=qa_id,
                doc_id=doc_id,
                tenant_id=TENANT_A if doc_id == _DOC else TENANT_B,
                section_id="sec_warranty" if doc_id == _DOC else "sec_other1",
                page=page,
                question=f"Question {qa_id}?",
                answer=options[answer_index],
                question_type="mcq",
                options=tuple(options),
                answer_index=answer_index,
            )
        )

    def qa_pair_counts(self, tenant_id: str, doc_ids: list[str]) -> dict[str, int]:
        return {
            doc_id: len(
                [r for r in self.rows.get(doc_id, []) if r.tenant_id == tenant_id]
            )
            for doc_id in doc_ids
        }

    def list_qa_pairs(
        self, tenant_id: str, doc_id: str, *, limit: int = 200, offset: int = 0
    ) -> list[QaPairRow]:
        rows = [r for r in self.rows.get(doc_id, []) if r.tenant_id == tenant_id]
        return rows[offset : offset + limit]


class FakeQuizSessions:
    """In-memory quiz session store mirroring the durable contract."""

    def __init__(self) -> None:
        self.sessions: dict[str, dict[str, object]] = {}
        self._counter = 0
        self.expire_all = False

    def create_session(
        self, tenant_id: str, doc_id: str, question_ids: list[str], ttl_seconds: int
    ) -> str:
        import datetime as _dt

        self._counter += 1
        session_id = f"quiz_{self._counter:04d}"
        self.sessions[session_id] = {
            "tenant_id": tenant_id,
            "doc_id": doc_id,
            "question_ids": list(question_ids),
            "expired": self.expire_all,
            "completed": False,
            "score": None,
            "created_at": _dt.datetime.now(_dt.UTC),
        }
        return session_id

    def load_session(
        self, tenant_id: str, session_id: str
    ) -> tuple[str, list[str], bool, bool]:
        session = self.sessions.get(session_id)
        if session is None or session["tenant_id"] != tenant_id:
            return "", [], False, False
        return (
            str(session["doc_id"]),
            list(session["question_ids"]),  # type: ignore[arg-type]
            bool(session["completed"]),
            bool(session["expired"]),
        )

    def complete_session(
        self, tenant_id: str, session_id: str, score: int | None = None
    ) -> None:
        session = self.sessions.get(session_id)
        if session is not None and session["tenant_id"] == tenant_id:
            session["completed"] = True
            session["score"] = score

    def list_completed_sessions(
        self, tenant_id: str, doc_id: str, *, limit: int = 20
    ) -> list[dict[str, object]]:
        attempts = [
            {
                "session_id": session_id,
                "score": session["score"],
                "total": len(session["question_ids"]),
                "created_at": session["created_at"],
            }
            for session_id, session in self.sessions.items()
            if session["tenant_id"] == tenant_id
            and session["doc_id"] == doc_id
            and session["completed"]
        ]
        attempts.sort(key=lambda item: str(item["created_at"]), reverse=True)
        return attempts[:limit]


@pytest.fixture
def quiz_fakes() -> tuple[FakeQaPairs, FakeQuizSessions]:
    """Provide the pair store and session store fakes, pre-seeded."""
    qa = FakeQaPairs()
    for index in range(6):
        qa.add_mcq(
            _DOC,
            f"qa_{index}",
            [f"option-{index}-a", f"option-{index}-b", "right-one", f"option-{index}-d"],
            answer_index=2,
            page=index + 1,
        )
    qa.add_mcq(
        "doc_other9", "qa_other", ["o-a", "o-b", "o-c", "o-d"], answer_index=0
    )
    return qa, FakeQuizSessions()


@pytest.fixture
def quiz_client(
    quiz_fakes: tuple[FakeQaPairs, FakeQuizSessions],
) -> TestClient:
    """A TestClient with the document + quiz stores overridden."""
    from backend.app.api.dependencies import get_document_store
    from tests.conftest import FakeDocumentStore

    qa, sessions = quiz_fakes
    app = create_app()
    app.dependency_overrides[get_document_store] = lambda: FakeDocumentStore()
    app.dependency_overrides[get_qa_pair_store] = lambda: qa
    app.dependency_overrides[get_quiz_session_store] = lambda: sessions
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


_AUTH = {"Authorization": f"Bearer {make_jwt(TENANT_A)}"}


class TestQuizStart:
    """POST /v1/documents/{doc_id}/quiz."""

    def test_start_returns_questions_without_answers(
        self, quiz_client: TestClient, quiz_fakes: tuple[FakeQaPairs, FakeQuizSessions]
    ) -> None:
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": 4}
        )
        assert response.status_code == 201
        body = response.json()
        assert body["total"] == 4
        assert len(body["questions"]) == 4
        for question in body["questions"]:
            assert set(question) == {"question_id", "question", "options", "section_id", "page"}
            assert "right-one" in question["options"]
        sessions = quiz_fakes[1]
        assert len(sessions.sessions) == 1
        recorded = next(iter(sessions.sessions.values()))
        assert len(recorded["question_ids"]) == 4  # type: ignore[index]

    def test_start_sampling_shuffles(
        self, quiz_client: TestClient
    ) -> None:
        first = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": 6}
        ).json()
        ids = [q["question_id"] for q in first["questions"]]
        assert sorted(ids) != ids, "sampling should not preserve insertion order"

    def test_start_without_mcq_pairs_404(
        self, quiz_client: TestClient, quiz_fakes: tuple[FakeQaPairs, FakeQuizSessions]
    ) -> None:
        quiz_fakes[0].rows[_DOC] = []
        response = quiz_client.post(f"/v1/documents/{_DOC}/quiz", headers=_AUTH)
        assert response.status_code == 404
        assert response.json()["code"] == "DOCUMENT_NOT_FOUND"

    def test_start_count_clamped_to_available(
        self, quiz_client: TestClient
    ) -> None:
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": 20}
        )
        assert response.status_code == 201
        assert response.json()["total"] == 6

    def test_start_cross_tenant_404(self, quiz_client: TestClient) -> None:
        other = {"Authorization": f"Bearer {make_jwt(TENANT_B)}"}
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz", headers=other
        )
        assert response.status_code == 404


class TestQuizSubmit:
    """POST /v1/documents/{doc_id}/quiz/{session_id}/submit."""

    def _start(self, client: TestClient, count: int = 6) -> dict[str, object]:
        return client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": count}
        ).json()

    def test_perfect_score_and_citations(
        self, quiz_client: TestClient
    ) -> None:
        started = self._start(quiz_client)
        answers = [
            {"question_id": q["question_id"], "choice": 2}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["score"] == body["total"] == 6
        for item in body["results"]:
            assert item["correct"] is True
            assert item["correct_option"] == "right-one"
            assert item["citation"]["page_end"] >= item["citation"]["page_start"] >= 1

    def test_wrong_choices_score_zero_but_reveal_answers(
        self, quiz_client: TestClient
    ) -> None:
        started = self._start(quiz_client)
        answers = [
            {"question_id": q["question_id"], "choice": 0}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        body = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        ).json()
        assert body["score"] == 0
        assert all(item["correct"] is False for item in body["results"])
        assert all(item["correct_index"] == 2 for item in body["results"])

    def test_resubmission_409(self, quiz_client: TestClient) -> None:
        started = self._start(quiz_client, count=2)
        answers = [
            {"question_id": q["question_id"], "choice": 2}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        first = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        )
        assert first.status_code == 200
        second = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        )
        assert second.status_code == 409
        assert second.json()["code"] == "QUIZ_ALREADY_GRADED"

    def test_unknown_session_404(self, quiz_client: TestClient) -> None:
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/quiz_missing/submit",
            headers=_AUTH,
            json={"answers": [{"question_id": "qa_0", "choice": 0}]},
        )
        assert response.status_code == 404

    def test_session_of_another_document_404(
        self, quiz_client: TestClient, quiz_fakes: tuple[FakeQaPairs, FakeQuizSessions]
    ) -> None:
        started = self._start(quiz_client, count=2)
        # Hijack the session to another doc id to simulate a mismatched submit.
        sessions = quiz_fakes[1]
        recorded = next(iter(sessions.sessions.values()))
        recorded["doc_id"] = "doc_other9"
        answers = [
            {"question_id": q["question_id"], "choice": 2}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        )
        assert response.status_code == 404

    def test_expired_session_404(
        self, quiz_client: TestClient, quiz_fakes: tuple[FakeQaPairs, FakeQuizSessions]
    ) -> None:
        started = self._start(quiz_client, count=2)
        quiz_fakes[1].expire_all = True
        for session in quiz_fakes[1].sessions.values():
            session["expired"] = True
        answers = [
            {"question_id": q["question_id"], "choice": 2}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        response = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        )
        assert response.status_code == 404

    def test_answer_for_unknown_question_is_ignored(
        self, quiz_client: TestClient
    ) -> None:
        started = self._start(quiz_client, count=2)
        answers = [
            {"question_id": "qa_ghost", "choice": 1},
            {"question_id": started["questions"][0]["question_id"], "choice": 2},  # type: ignore[index]
        ]
        body = quiz_client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        ).json()
        assert body["total"] == 2  # unknown answer does not grow the graded set
        assert body["score"] >= 1


class TestQuizHistory:
    """GET /v1/documents/{doc_id}/quiz/history."""

    def _start_and_submit(
        self, client: TestClient, count: int, choice: int
    ) -> dict[str, object]:
        started = client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": count}
        ).json()
        answers = [
            {"question_id": q["question_id"], "choice": choice}
            for q in started["questions"]  # type: ignore[union-attr]
        ]
        return client.post(
            f"/v1/documents/{_DOC}/quiz/{started['session_id']}/submit",
            headers=_AUTH,
            json={"answers": answers},
        ).json()

    def test_history_lists_graded_attempts_with_scores(
        self, quiz_client: TestClient
    ) -> None:
        self._start_and_submit(quiz_client, count=3, choice=2)
        self._start_and_submit(quiz_client, count=2, choice=0)
        response = quiz_client.get(f"/v1/documents/{_DOC}/quiz/history", headers=_AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["document_id"] == _DOC
        assert len(body["attempts"]) == 2
        assert body["best_score"] == 3
        assert all(a["total"] in (2, 3) for a in body["attempts"])

    def test_history_excludes_unfinished_sessions(
        self, quiz_client: TestClient
    ) -> None:
        quiz_client.post(
            f"/v1/documents/{_DOC}/quiz", headers=_AUTH, params={"count": 2}
        )  # started, never submitted
        response = quiz_client.get(f"/v1/documents/{_DOC}/quiz/history", headers=_AUTH)
        assert response.status_code == 200
        body = response.json()
        assert body["attempts"] == []
        # best_score is None and the response model excludes None members.
        assert body.get("best_score") is None

    def test_history_is_tenant_scoped(self, quiz_client: TestClient) -> None:
        self._start_and_submit(quiz_client, count=2, choice=2)
        other = {"Authorization": f"Bearer {make_jwt(TENANT_B)}"}
        response = quiz_client.get(f"/v1/documents/{_DOC}/quiz/history", headers=other)
        assert response.status_code == 404

    def test_history_limit_respected(self, quiz_client: TestClient) -> None:
        for _ in range(4):
            self._start_and_submit(quiz_client, count=1, choice=0)
        response = quiz_client.get(
            f"/v1/documents/{_DOC}/quiz/history",
            headers=_AUTH,
            params={"limit": 2},
        )
        assert len(response.json()["attempts"]) == 2
