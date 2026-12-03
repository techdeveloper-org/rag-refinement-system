"""Unit tests for the FR-006 targeted-retrieval additions and offline providers.

Covers the code paths added to make the stack run end-to-end without provider
credentials and to ground answers in retrieved text:

* ``ingestion.embedder.HashingEmbedder`` (deterministic, 1536-dim, unit norm)
* ``ingestion.embedder._project_to_embedding_dim`` (BGE-M3 1024 -> 1536 projection)
* ``router.local_llm.HeuristicRouterLLM`` (few-shot-blind TOC scoring)
* ``backend.app.adapters.generation.ExtractiveGenerationLLM`` (grounded answers)
* ``backend.app.adapters.stores.QdrantChunkRetriever`` scope filter + search
* ``backend.app.api.answer.retrieve_scoped_context`` (join + graceful degradation)
* ``backend.app.adapters.document_store`` async-DSN normalisation
* ``backend.app.api.dependencies`` provider selection
"""

from __future__ import annotations

import json
import math
from typing import Any

import pytest
from router.local_llm import HeuristicRouterLLM
from router.prompts import build_router_messages

from backend.app.adapters.document_store import SqlAlchemyDocumentStore
from backend.app.adapters.generation import ExtractiveGenerationLLM
from backend.app.adapters.stores import (
    NullRetriever,
    QdrantChunkRetriever,
    _point_uuid,
)
from backend.app.api.answer import retrieve_scoped_context
from backend.app.api.interfaces import (
    DependencyUnavailable,
    RetrievedPassage,
    RoutedSection,
    RouterDecision,
)
from ingestion.embedder import (
    EMBEDDING_DIM,
    BgeM3Embedder,
    HashingEmbedder,
    _project_to_embedding_dim,
)


def _section(section_id: str, title: str, **kwargs: Any) -> RoutedSection:
    """Build a RoutedSection with sensible defaults."""
    return RoutedSection(
        section_id=section_id,
        title=title,
        page_start=kwargs.pop("page_start", 1),
        page_end=kwargs.pop("page_end", 2),
        confidence=kwargs.pop("confidence", 0.9),
        document_id=kwargs.pop("document_id", "doc_x"),
        **kwargs,
    )


class TestHashingEmbedder:
    """The deterministic offline embedder."""

    def test_dimension_and_unit_norm(self) -> None:
        embedder = HashingEmbedder()
        vector = embedder.embed(["expense reimbursement policy"])[0]
        assert embedder.dimension == EMBEDDING_DIM
        assert len(vector) == EMBEDDING_DIM
        assert math.isclose(math.sqrt(sum(value * value for value in vector)), 1.0)

    def test_lexically_similar_texts_score_higher_than_unrelated(self) -> None:
        embedder = HashingEmbedder()
        base, similar, unrelated = embedder.embed(
            [
                "revenue recognition policy",
                "revenue recognition rules",
                "elephant migration patterns",
            ]
        )
        dot = lambda a, b: sum(x * y for x, y in zip(a, b, strict=False))  # noqa: E731
        assert dot(base, similar) > dot(base, unrelated)

    def test_deterministic_across_instances(self) -> None:
        assert HashingEmbedder().embed(["abc def"]) == HashingEmbedder().embed(["abc def"])

    def test_empty_text_yields_unit_vector(self) -> None:
        vector = HashingEmbedder().embed([""])[0]
        assert len(vector) == EMBEDDING_DIM
        assert math.isclose(math.sqrt(sum(value * value for value in vector)), 1.0)

    def test_custom_dimension_honoured(self) -> None:
        embedder = HashingEmbedder(dim=64)
        assert embedder.dimension == 64
        assert len(embedder.embed(["one two three"])[0]) == 64


class TestProjectToEmbeddingDim:
    """BGE-M3 1024-dim vectors must be projected onto the 1536-dim collection."""

    def test_short_vector_is_padded_and_normalised(self) -> None:
        projected = _project_to_embedding_dim([0.5] * 1024)
        assert len(projected) == EMBEDDING_DIM
        assert math.isclose(math.sqrt(sum(v * v for v in projected)), 1.0)

    def test_long_vector_is_truncated(self) -> None:
        projected = _project_to_embedding_dim([1.0] * (EMBEDDING_DIM + 10))
        assert len(projected) == EMBEDDING_DIM

    def test_zero_vector_stays_zero(self) -> None:
        assert _project_to_embedding_dim([0.0] * 1024) == [0.0] * EMBEDDING_DIM

    def test_bge_adapter_projects_its_output(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class _FakeModel:
            def encode(self, texts: list[str], return_dense: bool = True) -> dict[str, Any]:
                return {"dense_vecs": [[0.5] * 1024 for _ in texts]}

        embedder = BgeM3Embedder()
        monkeypatch.setattr(embedder, "_ensure_model", lambda: _FakeModel())
        vector = embedder.embed(["hello"])[0]
        assert len(vector) == EMBEDDING_DIM


TOC = [
    {
        "section_id": "sec_aaa1",
        "level": 1,
        "title": "2. Expense Reimbursement Policy",
        "page_start": 3,
        "page_end": 3,
        "summary": "Claims, mileage rate, hotel caps",
    },
    {
        "section_id": "sec_bbb2",
        "level": 1,
        "title": "4. Leave and Working Hours",
        "page_start": 5,
        "page_end": 5,
        "summary": "Annual leave and sick leave",
    },
]


def _routing_reply(llm: HeuristicRouterLLM, query: str) -> dict[str, Any]:
    """Run the offline router against the fixture TOC and return its parsed JSON."""
    system, messages = build_router_messages(
        query, TOC, [entry["section_id"] for entry in TOC], json.dumps(TOC)
    )
    import asyncio

    raw = asyncio.run(llm.complete(system, messages))
    return json.loads(raw)


class TestHeuristicRouterLLM:
    """Deterministic offline router."""

    def test_ranks_the_matching_section(self) -> None:
        reply = _routing_reply(
            HeuristicRouterLLM(), "What is the mileage reimbursement rate?"
        )
        assert reply["ranked_sections"][0]["section_id"] == "sec_aaa1"
        assert reply["ranked_sections"][0]["confidence"] == pytest.approx(1.0)
        assert "sec_aaa1" in [item["section_id"] for item in reply["ranked_sections"]]

    def test_ignores_the_few_shot_example_toc(self) -> None:
        # The prompt is few-shot primed with an unrelated "Warranty Terms" TOC; the
        # offline router must score only the live (final) user turn.
        reply = _routing_reply(HeuristicRouterLLM(), "How much annual leave is there?")
        ids = [item["section_id"] for item in reply["ranked_sections"]]
        assert ids and all(section_id in {"sec_aaa1", "sec_bbb2"} for section_id in ids)

    def test_no_overlap_returns_empty_ranking(self) -> None:
        reply = _routing_reply(HeuristicRouterLLM(), "quantum chromodynamics lattice")
        assert reply["ranked_sections"] == []
        assert "fallback" in reply["rationale"].lower()

    def test_rationale_names_the_shared_terms(self) -> None:
        """The rationale must explain the match (regression: silent LLM failure).

        The router graph swallows routing-LLM exceptions and reports a fallback, so a
        crash inside ``complete`` would silently disable routing. This test pins the
        rationale content so such a regression fails loudly here instead.
        """
        reply = _routing_reply(
            HeuristicRouterLLM(), "What is the mileage reimbursement rate for travel?"
        )
        assert reply["rationale"]
        assert "strongest match" in reply["rationale"]
        assert "shared term(s): none" not in reply["rationale"]

    def test_never_emits_an_id_outside_the_allow_list(self) -> None:
        reply = _routing_reply(HeuristicRouterLLM(), "expense policy annual leave")
        allowed = {entry["section_id"] for entry in TOC}
        assert {item["section_id"] for item in reply["ranked_sections"]} <= allowed

    def test_unparseable_toc_yields_empty_ranking(self) -> None:
        llm = HeuristicRouterLLM()
        import asyncio

        raw = asyncio.run(
            llm.complete("sys", [{"role": "user", "content": "<<TOC>>not json<</TOC>>"}])
        )
        assert json.loads(raw)["ranked_sections"] == []


class TestExtractiveGenerationLLM:
    """Grounded, deterministic answer synthesis."""

    @staticmethod
    def _collect(llm: ExtractiveGenerationLLM, query: str, sections: list[RoutedSection]) -> str:
        import asyncio

        async def _run() -> str:
            return "".join([chunk async for chunk in llm.stream_answer(query, sections)])

        return asyncio.run(_run())

    def test_answer_quotes_evidence_and_cites_pages(self) -> None:
        sections = [
            _section(
                "sec_aaa1",
                "Expense Policy",
                page_start=3,
                page_end=3,
                context=(
                    "The standard mileage reimbursement rate is 0.42 USD per kilometre "
                    "for approved business travel. Alcohol is never reimbursable."
                ),
            )
        ]
        answer = self._collect(
            ExtractiveGenerationLLM(), "What is the mileage reimbursement rate?", sections
        )
        assert "0.42" in answer
        assert "Expense Policy" in answer
        assert "pp. 3-3" in answer

    def test_no_context_states_no_evidence_rather_than_inventing(self) -> None:
        answer = self._collect(
            ExtractiveGenerationLLM(),
            "What is the mileage rate?",
            [_section("sec_aaa1", "Expense Policy")],
        )
        assert "No passage text was available" in answer
        assert "Expense Policy (pp. 1-2)" in answer

    def test_no_sections_says_no_routing_scope(self) -> None:
        answer = self._collect(ExtractiveGenerationLLM(), "anything", [])
        assert "No section met the routing confidence threshold" in answer

    def test_streams_in_multiple_fragments(self) -> None:
        import asyncio

        sections = [_section("s", "T", context="A" * 200)]

        async def _count() -> int:
            return len([c async for c in ExtractiveGenerationLLM().stream_answer("A", sections)])

        assert asyncio.run(_count()) > 1


class _Hit:
    """Minimal Qdrant ScoredPoint stand-in."""

    def __init__(self, payload: dict[str, Any], score: float = 0.9) -> None:
        self.payload = payload
        self.score = score
        self.id = "uuid-1"


class _FakeQdrant:
    """Qdrant client stand-in recording the query it received."""

    def __init__(self, hits: list[_Hit] | None = None, raise_error: bool = False) -> None:
        self.hits = hits or []
        self.raise_error = raise_error
        self.calls: list[dict[str, Any]] = []

    def query_points(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.raise_error:
            raise RuntimeError("boom")
        return type("Response", (), {"points": self.hits})()


class _StubEmbedder:
    """Embedder stub returning a fixed unit vector."""

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (EMBEDDING_DIM - 1) for _ in texts]


class TestQdrantChunkRetriever:
    """Targeted retrieval scope + result mapping."""

    def test_scope_filter_requires_tenant(self) -> None:
        with pytest.raises(ValueError):
            QdrantChunkRetriever._scope_filter("  ", ["sec_1"], ["doc_1"])

    def test_scope_filter_is_none_without_any_scope(self) -> None:
        assert QdrantChunkRetriever._scope_filter("tenant", [], []) is None

    def test_scope_filter_prefers_sections_then_falls_back_to_documents(self) -> None:
        with_sections = QdrantChunkRetriever._scope_filter("tenant", ["sec_1"], ["doc_1"])
        assert {condition.key for condition in with_sections.must} == {
            "tenant_id",
            "section_id",
        }
        doc_only = QdrantChunkRetriever._scope_filter("tenant", [], ["doc_1"])
        assert {condition.key for condition in doc_only.must} == {"tenant_id", "doc_id"}

    def test_retrieve_returns_passages(self) -> None:
        hit = _Hit(
            {
                "chunk_id": "chunk-1",
                "section_id": "sec_1",
                "doc_id": "doc_1",
                "tenant_id": "tenant",
                "page": 4,
                "text": "the mileage rate is 0.42",
            },
            score=0.77,
        )
        client = _FakeQdrant([hit])
        retriever = QdrantChunkRetriever(_StubEmbedder(), client=client)
        passages = retriever.retrieve(
            tenant_id="tenant",
            query="mileage",
            section_ids=["sec_1"],
            doc_ids=["doc_1"],
            top_k=3,
        )
        assert len(passages) == 1
        assert passages[0].text == "the mileage rate is 0.42"
        assert passages[0].page == 4
        assert passages[0].score == pytest.approx(0.77)
        assert client.calls[0]["limit"] == 3

    def test_retrieve_skips_legacy_points_without_text(self) -> None:
        client = _FakeQdrant([_Hit({"chunk_id": "c", "section_id": "sec_1"})])
        retriever = QdrantChunkRetriever(_StubEmbedder(), client=client)
        assert (
            retriever.retrieve(
                tenant_id="tenant", query="q", section_ids=["sec_1"], doc_ids=["doc_1"]
            )
            == []
        )

    def test_retrieve_returns_empty_without_scope(self) -> None:
        retriever = QdrantChunkRetriever(_StubEmbedder(), client=_FakeQdrant())
        assert (
            retriever.retrieve(
                tenant_id="tenant", query="q", section_ids=[], doc_ids=[], top_k=5
            )
            == []
        )

    def test_retrieve_wraps_client_errors(self) -> None:
        retriever = QdrantChunkRetriever(_StubEmbedder(), client=_FakeQdrant(raise_error=True))
        with pytest.raises(DependencyUnavailable):
            retriever.retrieve(
                tenant_id="tenant", query="q", section_ids=["sec_1"], doc_ids=["doc_1"]
            )

    def test_null_retriever_returns_nothing(self) -> None:
        assert (
            NullRetriever().retrieve(
                tenant_id="t", query="q", section_ids=["s"], doc_ids=["d"]
            )
            == []
        )

    def test_point_uuid_is_deterministic_and_uuid_shaped(self) -> None:
        first = _point_uuid("a" * 64)
        assert first == _point_uuid("a" * 64)
        assert first != _point_uuid("b" * 64)
        assert len(first) == 36 and first.count("-") == 4


class _StubRetriever:
    """Retriever stub returning a canned passage list or raising."""

    def __init__(self, passages: list[RetrievedPassage] | None = None, error: bool = False) -> None:
        self.passages = passages or []
        self.error = error

    def retrieve(self, **kwargs: Any) -> list[RetrievedPassage]:
        if self.error:
            raise DependencyUnavailable("vector store down")
        return self.passages


class TestRetrieveScopedContext:
    """Joining retrieved passages onto routed sections (FR-006)."""

    def test_attaches_context_per_section(self) -> None:
        decision = RouterDecision(
            relevant_sections=[_section("sec_1", "Expense"), _section("sec_2", "Leave")],
            fallback=False,
            routing_time_ms=3,
        )
        retriever = _StubRetriever(
            [
                RetrievedPassage("c1", "sec_1", "doc_x", 3, "mileage is 0.42", 0.9),
                RetrievedPassage("c2", "sec_1", "doc_x", 3, "hotel cap is 180", 0.5),
            ]
        )
        enriched, _diag = retrieve_scoped_context(
            retriever, "tenant", "mileage", decision, "doc_x"
        )
        assert "0.42" in enriched[0].context
        assert enriched[0].context.index("0.42") < enriched[0].context.index("hotel")
        assert enriched[1].context == ""
        assert enriched[0].confidence == decision.relevant_sections[0].confidence

    def test_degrades_when_retrieval_fails(self) -> None:
        decision = RouterDecision(
            relevant_sections=[_section("sec_1", "Expense")], fallback=False, routing_time_ms=1
        )
        enriched, _diag = retrieve_scoped_context(
            _StubRetriever(error=True), "tenant", "q", decision, "doc_x"
        )
        assert enriched[0].context == ""
        assert enriched[0].section_id == "sec_1"

    def test_empty_decision_returns_empty(self) -> None:
        decision = RouterDecision(relevant_sections=[], fallback=True, routing_time_ms=1)
        sections, diagnostics = retrieve_scoped_context(
            _StubRetriever(), "tenant", "q", decision, "doc_x"
        )
        assert sections == []
        assert diagnostics is None

    def test_context_is_capped(self) -> None:
        decision = RouterDecision(
            relevant_sections=[_section("sec_1", "Big")], fallback=False, routing_time_ms=1
        )
        retriever = _StubRetriever(
            [RetrievedPassage("c1", "sec_1", "doc_x", 1, "x" * 5000, 0.9)]
        )
        enriched, _diag = retrieve_scoped_context(
            retriever, "tenant", "q", decision, "doc_x"
        )
        assert len(enriched[0].context) == 2000


class TestAsyncUrlNormalisation:
    """Plain DSNs must resolve to an async driver (the 500-everything bug)."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("postgresql://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
            ("postgresql+asyncpg://u:p@h/db", "postgresql+asyncpg://u:p@h/db"),
            ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
            ("sqlite:///x.db", "sqlite+aiosqlite:///x.db"),
            ("sqlite+aiosqlite:///x.db", "sqlite+aiosqlite:///x.db"),
            ("mysql://u:p@h/db", "mysql://u:p@h/db"),
        ],
    )
    def test_normalisation(self, raw: str, expected: str) -> None:
        assert SqlAlchemyDocumentStore.normalize_async_url(raw) == expected


class TestProviderSelection:
    """LLM_PROVIDER / EMBEDDING_PROVIDER wiring in the composition root."""

    def test_offline_providers_are_selected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.app.api.dependencies as deps
        from backend.app.settings import get_settings

        monkeypatch.setenv("LLM_PROVIDER", "offline")
        monkeypatch.setenv("EMBEDDING_PROVIDER", "offline")
        get_settings.cache_clear()
        deps._generation_llm_cache = None
        try:
            assert isinstance(deps._build_router_llm(), HeuristicRouterLLM)
            assert isinstance(deps.build_embedder(), HashingEmbedder)
            assert isinstance(deps._generation_llm_singleton(), ExtractiveGenerationLLM)
        finally:
            get_settings.cache_clear()
            deps._generation_llm_cache = None

    def test_hosted_providers_are_the_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import backend.app.api.dependencies as deps
        from backend.app.settings import get_settings

        monkeypatch.setenv("LLM_PROVIDER", "anthropic")
        monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")
        get_settings.cache_clear()
        try:
            assert deps._build_router_llm() is None
            assert type(deps.build_embedder()).__name__ == "FallbackEmbedder"
        finally:
            get_settings.cache_clear()

    def test_retriever_is_null_without_a_vector_store(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.app.api.dependencies as deps
        from backend.app.settings import get_settings

        monkeypatch.delenv("QDRANT_URL", raising=False)
        get_settings.cache_clear()
        deps._retriever_cache = None
        try:
            assert isinstance(deps.get_retriever(), NullRetriever)
        finally:
            get_settings.cache_clear()
            deps._retriever_cache = None

    def test_retriever_is_qdrant_backed_when_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import backend.app.api.dependencies as deps
        from backend.app.settings import get_settings

        monkeypatch.setenv("QDRANT_URL", "http://localhost:6333")
        get_settings.cache_clear()
        deps._retriever_cache = None
        try:
            from backend.app.adapters.retrieval import HybridRetriever

            assert isinstance(deps.get_retriever(), HybridRetriever)
        finally:
            get_settings.cache_clear()
            deps._retriever_cache = None
