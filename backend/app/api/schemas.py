"""Pydantic v2 request/response models mirroring openapi.yaml.

Each model maps one-to-one to a schema in
``docs/phase-1-api-contracts/openapi.yaml`` with identical field names,
constraints, and ``additionalProperties: false`` semantics (enforced via
``model_config = {"extra": "forbid"}``). Validation at this boundary is the
first line of input defence (common-standards Rule 2; NFR-008).

The ``RouteRequest`` model encodes the ``oneOf(document_id | document_ids)``
contract: providing both or neither is a validation error surfaced as 422
VALIDATION_ERROR (AC-ADV-001).
"""

from __future__ import annotations

import datetime as _dt
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_DOC_ID_PATTERN = r"^doc_[A-Za-z0-9]{6,}$"
_SECTION_ID_PATTERN = r"^sec_[A-Za-z0-9]{6,}$"
_QUERY_ID_PATTERN = r"^qry_[A-Za-z0-9_\-]{6,}$"
_TOKEN_REDUCTION_PATTERN = r"^[0-9]{1,3}%$"  # noqa: S105  # nosec B105 - regex, not a secret

DocumentId = Annotated[str, Field(pattern=_DOC_ID_PATTERN)]
SectionId = Annotated[str, Field(pattern=_SECTION_ID_PATTERN)]
QueryId = Annotated[str, Field(pattern=_QUERY_ID_PATTERN)]
Confidence = Annotated[float, Field(ge=0.0, le=1.0)]
ResidencyRegion = Literal["IN", "EU", "US", "GLOBAL"]
_PageNumber = Annotated[int, Field(ge=1)]
PageRange = Annotated[list[_PageNumber], Field(min_length=2, max_length=2)]


class _Strict(BaseModel):
    """Base model that forbids unknown fields (additionalProperties: false)."""

    model_config = ConfigDict(extra="forbid")


class RouteRequest(_Strict):
    """Body of POST /v1/route (routeQuery).

    Exactly one of ``document_id`` or ``document_ids`` must be supplied
    (oneOf); both or neither is a 422 validation error (AC-ADV-001).
    """

    document_id: DocumentId | None = None
    document_ids: Annotated[list[DocumentId], Field(min_length=1, max_length=25)] | None = None
    collection_id: str | None = Field(default=None, min_length=3, max_length=64)
    """Route across a named corpus (Phase 5.2). Mutually exclusive with the
    document selectors; the collection is resolved to its documents server-side so
    a caller never has to enumerate ids it may not own."""
    query: Annotated[str, Field(min_length=1, max_length=4000)]
    confidence_threshold: Confidence = 0.7
    max_sections: Annotated[int, Field(ge=1, le=20)] = 3
    rerank: bool = False

    @field_validator("document_ids")
    @classmethod
    def _document_ids_unique(cls, v: list[str]) -> list[str]:
        """Reject duplicate entries in document_ids to prevent amplified vector-store queries.

        Args:
            v: The raw list of document ids.

        Returns:
            The validated list of document ids.

        Raises:
            ValueError: When any document id appears more than once.
        """
        if len(set(v)) != len(v):
            raise ValueError("document_ids must be unique")
        return v

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, v: str) -> str:
        """Reject whitespace-only queries that pass min_length=1.

        Args:
            v: The raw query string.

        Returns:
            The stripped query string.

        Raises:
            ValueError: When the query is blank after stripping.
        """
        stripped = v.strip()
        if not stripped:
            raise ValueError("query must not be blank or whitespace-only")
        return stripped

    @model_validator(mode="after")
    def _exactly_one_target(self) -> RouteRequest:
        """Enforce the oneOf(document_id | document_ids) contract.

        Returns:
            The validated model.

        Raises:
            ValueError: When both or neither document selector is provided.
        """
        selectors = sum(
            1
            for value in (self.document_id, self.document_ids, self.collection_id)
            if value is not None
        )
        if selectors != 1:
            raise ValueError(
                "exactly one of document_id, document_ids or collection_id must be "
                "provided"
            )
        return self


class RelevantSection(_Strict):
    """A routed section with its authoritative page range and confidence."""

    section_id: SectionId
    document_id: DocumentId | None = None
    title: str
    page_start: Annotated[int, Field(ge=1)]
    page_end: Annotated[int, Field(ge=1)]
    confidence: Confidence

    @model_validator(mode="after")
    def _page_range_valid(self) -> RelevantSection:
        """Validate page_start <= page_end."""
        if self.page_start > self.page_end:
            raise ValueError(
                f"page_start ({self.page_start}) must be <= page_end ({self.page_end})"
            )
        return self


class RouteResponse(_Strict):
    """Body of a successful routeQuery (RouteResponse schema)."""

    query_id: QueryId
    relevant_sections: list[RelevantSection]
    page_ranges: list[PageRange]
    confidence: list[Confidence]
    fallback: bool
    rerank_applied: bool = False
    routing_time_ms: Annotated[int, Field(ge=0)]
    rationale: str | None = None
    estimated_token_reduction: Annotated[str, Field(pattern=_TOKEN_REDUCTION_PATTERN)] | None = None


class AnswerRequest(_Strict):
    """Body of POST /v1/answer (answerQuery) - single document only (ADV-006)."""

    document_id: DocumentId
    query: Annotated[str, Field(min_length=1, max_length=4000)]
    confidence_threshold: Confidence = 0.7
    max_sections: Annotated[int, Field(ge=1, le=20)] = 3
    rerank: bool = False
    no_retention: bool = False

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, v: str) -> str:
        """Reject whitespace-only queries that pass min_length=1.

        Args:
            v: The raw query string.

        Returns:
            The stripped query string.

        Raises:
            ValueError: When the query is blank after stripping.
        """
        stripped = v.strip()
        if not stripped:
            raise ValueError("query must not be blank or whitespace-only")
        return stripped


class Passage(_Strict):
    """A retrieved evidence passage that grounded the answer (FR-006).

    Exposed on the ``final`` SSE event so the personal tool can show which chunks
    inside the routed sections actually supported the answer.
    """

    chunk_id: str
    section_id: SectionId | None = None
    section_title: str | None = None
    page: Annotated[int, Field(ge=0)] = 0
    score: float = 0.0
    text: str


class Citation(_Strict):
    """A cited section in an answer (Citation schema)."""

    section_id: SectionId | None = None
    section_title: str
    page_start: Annotated[int, Field(ge=1)]
    page_end: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def _validate_page_range(self) -> Citation:
        """Validate page_start <= page_end.

        Returns:
            The validated Citation model.

        Raises:
            ValueError: When page_start exceeds page_end.
        """
        if self.page_start is not None and self.page_end is not None:
            if self.page_start > self.page_end:
                raise ValueError(
                    f"page_start ({self.page_start}) must be <= page_end ({self.page_end})"
                )
        return self


class RoutingSummary(_Strict):
    """The routing projection carried on the SSE final event (RoutingSummary)."""

    sections: list[SectionId]
    confidence: list[Confidence]
    fallback: bool
    rationale: str | None = None


class TokenEvent(_Strict):
    """SSE ``event: token`` data payload (TokenEvent schema)."""

    query_id: QueryId | None = None
    token: str


class AnswerFinalEvent(_Strict):
    """SSE ``event: final`` data payload (AnswerFinalEvent schema)."""

    query_id: QueryId | None = None
    answer: str
    citations: list[Citation]
    routing: RoutingSummary
    # FR-006 additive field: the evidence actually retrieved inside the routed
    # scope. Optional so the published contract shape stays valid when targeted
    # retrieval is unavailable (NFR-013).
    passages: list[Passage] | None = None
    # FR-013/FR-015/FR-016 additive field: how the evidence was retrieved
    # (hybrid on/off, fusion, rerank, query expansions, latency).
    retrieval: dict[str, object] | None = None


class TocEntry(_Strict):
    """A single table-of-contents entry (TocEntry schema)."""

    section_id: SectionId
    level: Annotated[int, Field(ge=0)]
    title: str
    page_start: Annotated[int, Field(ge=1)]
    page_end: Annotated[int, Field(ge=1)]
    summary: str | None = None

    @model_validator(mode="after")
    def _page_range_valid(self) -> TocEntry:
        """Validate page_start <= page_end."""
        if self.page_start > self.page_end:
            raise ValueError(
                f"page_start ({self.page_start}) must be <= page_end ({self.page_end})"
            )
        return self


class IngestResponse(_Strict):
    """Body of a successful ingestDocument (IngestResponse schema)."""

    doc_id: DocumentId
    title: str | None = None
    total_pages: Annotated[int, Field(ge=0)] | None = None
    toc: list[TocEntry]
    ingest_status: Literal["indexed", "fallback_only", "ephemeral"]
    deduplicated: bool
    qa_pairs_generated: Annotated[int, Field(ge=0)] = 0


class TocResponse(_Strict):
    """Body of getDocumentToc (TocResponse schema)."""

    document_id: DocumentId
    fallback_only: bool
    toc: list[TocEntry]


class Document(_Strict):
    """Document metadata (Document schema)."""

    doc_id: DocumentId
    title: str | None = None
    total_pages: Annotated[int, Field(ge=0)]
    domain: str | None = None
    residency_region: ResidencyRegion
    fallback_only: bool
    created_at: str | None = None
    qa_pair_count: Annotated[int, Field(ge=0)] = 0


class QaPairEntry(_Strict):
    """One generated self-study question/answer pair (STORY-039)."""

    qa_id: str
    section_id: str
    page: Annotated[int, Field(ge=1)]
    question: str
    answer: str
    question_type: Literal["short_answer", "mcq"] = "short_answer"
    options: list[str] | None = None
    answer_index: Annotated[int, Field(ge=0, le=3)] | None = None


class QaDatasetResponse(_Strict):
    """Body of getDocumentQaDataset - a document's generated study set."""

    document_id: DocumentId
    total_count: Annotated[int, Field(ge=0)]
    data: list[QaPairEntry]


class Pagination(_Strict):
    """Pagination envelope (Pagination schema)."""

    page: Annotated[int, Field(ge=1)]
    page_size: Annotated[int, Field(ge=1)]
    total_count: Annotated[int, Field(ge=0)]
    total_pages: Annotated[int, Field(ge=0)]


class DocumentListResponse(_Strict):
    """Body of listDocuments (DocumentListResponse schema)."""

    data: list[Document]
    pagination: Pagination


class PiiField(_Strict):
    """A PII field located in a document's stored data (PiiField schema)."""

    field: str
    location: str
    category: str | None = None


class DataAccessExport(_Strict):
    """Body of exportDocumentData (DataAccessExport schema, DPDP access)."""

    doc_id: DocumentId
    generated_at: str
    document: Document
    sections: list[TocEntry]
    pii_fields: list[PiiField]
    # Derived study content held for the caller's document: the generated
    # Q&A dataset and the caller's graded quiz attempts. Omitted when the
    # document has none, so legacy consumers see the original shape.
    qa_pairs: list[QaPairEntry] | None = None
    quiz_attempts: list[QuizAttempt] | None = None


class ErasureReceipt(_Strict):
    """Body of a successful deleteDocument (ErasureReceipt schema)."""

    doc_id: DocumentId
    erased: bool
    accepted_at: str


class QuizQuestion(_Strict):
    """One quiz question as served at start - answers withheld server-side."""

    question_id: str
    question: str
    options: list[str]
    section_id: str
    page: Annotated[int, Field(ge=1)]


class QuizStartResponse(_Strict):
    """Body of startDocumentQuiz - the sampled questions, answers withheld."""

    session_id: str
    document_id: DocumentId
    total: Annotated[int, Field(ge=1)]
    expires_in_seconds: Annotated[int, Field(ge=1)]
    questions: list[QuizQuestion]


class QuizAnswerIn(_Strict):
    """One submitted answer (the chosen option index)."""

    question_id: str
    choice: Annotated[int, Field(ge=0, le=3)]


class QuizSubmitRequest(_Strict):
    """Body of submitDocumentQuiz - the caller's chosen option per question."""

    answers: Annotated[list[QuizAnswerIn], Field(min_length=1, max_length=20)]


class QuizCitation(_Strict):
    """The section a quiz question came from (post-submission citation)."""

    section_id: str
    title: str
    page_start: Annotated[int, Field(ge=1)]
    page_end: Annotated[int, Field(ge=1)]


class QuizResultItem(_Strict):
    """Per-question grading outcome, with the answer now revealed."""

    question_id: str
    question: str
    chosen: Annotated[int, Field(ge=0, le=3)]
    correct: bool
    correct_index: Annotated[int, Field(ge=0, le=3)]
    correct_option: str
    citation: QuizCitation


class QuizResultResponse(_Strict):
    """Body of submitDocumentQuiz - score plus per-question outcomes."""

    session_id: str
    document_id: DocumentId
    score: Annotated[int, Field(ge=0)]
    total: Annotated[int, Field(ge=1)]
    results: list[QuizResultItem]


class QuizAttempt(_Strict):
    """One graded quiz attempt in a document's history."""

    session_id: str
    score: Annotated[int | None, Field(ge=0)] = None
    total: Annotated[int, Field(ge=1)]
    created_at: _dt.datetime


class QuizHistoryResponse(_Strict):
    """Body of getDocumentQuizHistory - a document's graded attempts."""

    document_id: DocumentId
    attempts: list[QuizAttempt]
    best_score: Annotated[int | None, Field(ge=0)] = None
