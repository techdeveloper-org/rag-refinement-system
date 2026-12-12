"""SQLAlchemy 2.0 typed models for the RAG Refinement structure store.

These models mirror ``migrations/001_documents_sections.sql`` one-to-one. They
are the relational Level-1 (Document) and Level-2 (Section) hierarchy that feeds
the router and the Qdrant payload filter (HLD section 4.1/4.2, ADR-10).

Design invariants (kept identical to the DDL):
    * ``section_id`` is the universal join/filter key across Document -> Section
      -> Qdrant chunk (HLD section 4.1, OAQ-3).
    * No chunk vectors are stored here. Vectors live ONLY in Qdrant (ADR-2);
      there is deliberately no vector / embedding column on any model.
    * ``tenant_id`` is NOT NULL on every row - the row-level IDOR guard that
      makes cross-tenant reads impossible without an explicit tenant filter
      (OAQ-5; AGREED CONTRACT python-backend-engineer <-> database-engineer).
    * ``page_start <= page_end`` is enforced by a table CHECK; Postgres sections
      are the single source of truth for page ranges (OAQ-3).
    * ``pii_flags`` / ``residency_region`` carry DPDP metadata (FR-028/FR-029)
      as field-name annotations only - never PII values.
    * ``ErasureOutbox`` + ``Document.tombstoned_at`` implement the OAQ-2 outbox
      + reconciliation sweep that lets Qdrant cleanup reconcile a deletion.

All access through these models uses SQLAlchemy's parameter binding, so queries
are parameterized by construction (no string-concatenated SQL).
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    mapped_column,
    relationship,
)

INGEST_STATUS_VALUES: tuple[str, ...] = ("indexed", "fallback_only", "ephemeral")
"""Allowed ``documents.ingest_status`` values (matches IngestResponse enum)."""

RESIDENCY_REGION_VALUES: tuple[str, ...] = ("IN", "EU", "US", "GLOBAL")
"""Allowed ``documents.residency_region`` values (matches Document enum)."""

ERASURE_STORE_VALUES: tuple[str, ...] = ("qdrant", "object_store", "postgres")
"""Stores a tombstone can target in the OAQ-2 outbox."""

ERASURE_STATUS_VALUES: tuple[str, ...] = ("pending", "done", "error")
"""Lifecycle states of an erasure-outbox tombstone row."""


class Base(DeclarativeBase):
    """Declarative base for all structure-store models."""


# ---------------------------------------------------------------------------
# SQLite portability shims.
#
# PostgreSQL is the production structure store (ADR-10), and the models use
# Postgres-native ``JSONB`` plus ``BIGINT IDENTITY`` primary keys. Registering
# dialect-specific compilation for SQLite lets the exact same models run against
# a local SQLite file, which is what the zero-dependency development mode
# (``DATABASE_URL=sqlite+aiosqlite:///...``) and the end-to-end harness use. These
# shims only affect DDL rendering for the SQLite dialect; Postgres DDL is
# unchanged.
# ---------------------------------------------------------------------------
@compiles(JSONB, "sqlite")
def _compile_jsonb_as_json(
    type_: object, compiler: object, **kw: object
) -> str:
    """Render the Postgres ``JSONB`` type as ``JSON`` for SQLite DDL."""
    return "JSON"


@compiles(BigInteger, "sqlite")
def _compile_bigint_as_integer(
    type_: object, compiler: object, **kw: object
) -> str:
    """Render ``BIGINT`` as ``INTEGER`` so a SQLite primary key autoincrements."""
    return "INTEGER"


class Document(Base):
    """Level-1 document metadata (PostgreSQL ``documents`` table, ADR-10).

    Holds document management metadata (AC-024) plus the DPDP residency / PII
    annotations. ``content_hash`` backs idempotent re-upload dedup (OAQ-1) and is
    nullable because the ephemeral no-retention path persists no hash.
    ``tombstoned_at`` is the OAQ-2 erasure tombstone making the row invisible to
    ``GET`` while the reconciliation sweep removes downstream vectors.
    """

    __tablename__ = "documents"

    doc_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_pages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    domain: Mapped[str | None] = mapped_column(Text, nullable=True)
    ingest_status: Mapped[str] = mapped_column(
        Enum(*INGEST_STATUS_VALUES, name="ingest_status"),
        nullable=False,
        default="indexed",
    )
    fallback_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    residency_region: Mapped[str] = mapped_column(
        Enum(*RESIDENCY_REGION_VALUES, name="residency_region"),
        nullable=False,
        default="GLOBAL",
    )
    content_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    pii_flags: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    tombstoned_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    sections: Mapped[list[Section]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        CheckConstraint("total_pages >= 0", name="documents_total_pages_nonneg"),
        # Canonical DDL: migrations/004_fix_tenant_hash_partial_index.sql (#206).
        # Keep the partial predicate in sync with that migration: it excludes
        # rows with no hash AND tombstoned rows, so a soft-deleted document no
        # longer blocks re-upload of the same content under the same tenant.
        Index(
            "uq_documents_tenant_hash",
            "tenant_id",
            "content_hash",
            unique=True,
            postgresql_where=content_hash.isnot(None) & tombstoned_at.is_(None),
            # Mirror the Postgres partial predicate on SQLite (dev/e2e mode) so a
            # tombstoned row and its post-erasure re-ingest generation can share
            # a content hash there too (prodtest finding F2).
            sqlite_where=content_hash.isnot(None) & tombstoned_at.is_(None),
        ),
        Index("idx_documents_tenant_id", "tenant_id"),
        Index("idx_documents_domain", "domain"),
        Index(
            "idx_documents_content_hash",
            "content_hash",
            postgresql_where=content_hash.isnot(None),
            sqlite_where=content_hash.isnot(None),
        ),
    )


class Section(Base):
    """Level-2 section with authoritative page range (``sections`` table).

    ``section_id`` is the universal key. ``tenant_id`` is duplicated here so a
    direct section read is tenant-scoped without a join (IDOR guard). The
    ``ON DELETE CASCADE`` foreign key removes sections with their document. There
    is intentionally no vector column - chunk vectors live only in Qdrant.
    """

    __tablename__ = "sections"

    section_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doc_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    page_start: Mapped[int] = mapped_column(Integer, nullable=False)
    page_end: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    pii_flags: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict
    )
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    document: Mapped[Document] = relationship(back_populates="sections")

    __table_args__ = (
        CheckConstraint("level >= 1", name="sections_level_nonneg"),
        CheckConstraint("page_start >= 1", name="sections_page_start_positive"),
        CheckConstraint(
            "page_start <= page_end", name="sections_page_range_valid"
        ),
        Index("idx_sections_doc_id_page_start", "doc_id", "page_start"),
        Index("idx_sections_tenant_id", "tenant_id"),
    )


class ErasureOutbox(Base):
    """OAQ-2 erasure outbox row - one tombstone per ``(doc_id, store)``.

    Written inside the ``DELETE /v1/documents/{id}`` transaction. A worker
    deletes the target store's data and a periodic sweep reconciles any orphan
    whose ``doc_id`` is tombstoned, so Qdrant vector cleanup stays consistent
    with the Postgres erasure (DPDP FR-025, HLD OAQ-2).
    """

    __tablename__ = "erasure_outbox"

    outbox_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    doc_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
    )
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    store: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        Text, nullable=False, default="pending"
    )
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    processed_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "store IN ('qdrant', 'object_store', 'postgres')",
            name="erasure_outbox_store_valid",
        ),
        CheckConstraint(
            "status IN ('pending', 'done', 'error')",
            name="erasure_outbox_status_valid",
        ),
        Index("idx_erasure_outbox_status", "status"),
        Index("idx_erasure_outbox_doc_id", "doc_id"),
    )


class ApiKey(Base):
    """Hashed-at-rest enterprise API key (STORY-038, prodtest finding F1).

    The previous in-memory ``ApiKeyStore`` meant a fresh deployment started with
    zero keys and ``X-API-Key`` could never succeed, and no replica could see
    keys registered against another replica. This table is the production
    replacement: only the salted HMAC-SHA-256 digest is stored - the plaintext
    key is never persisted. Keys are provisioned out of band (operator CLI /
    secret manager) and seeded from the ``API_KEYS`` environment variable at
    startup.
    """

    __tablename__ = "api_keys"

    key_hash: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    # Added by migration 010: the self-serve API-key surface needs a human label, a
    # non-secret prefix so a user can recognise a key, a last-used stamp and a
    # revocation time. Scopes are stored as a JSON list (route/answer/documents).
    name: Mapped[str | None] = mapped_column(Text)
    prefix: Mapped[str | None] = mapped_column(Text)
    last_used_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[_dt.datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(Text)
    scopes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=lambda: ["route", "answer", "documents"]
    )

    __table_args__ = (
        Index("idx_api_keys_tenant_id", "tenant_id"),
        Index("idx_api_keys_active_tenant", "tenant_id", postgresql_where=active),
    )


class QaPair(Base):
    """Generated study question/answer pair (STORY-039).

    Every ingested document gains a self-study dataset: per section, an LLM
    (Gemini when configured, deterministic offline otherwise) proposes questions
    a reader could ask, with answers grounded in that section's text. Pairs are
    persisted here for display/export while the QUESTION embedding goes into
    Qdrant (payload ``kind="qa_pair"``) so question-style queries retrieve the
    stored answer through the normal section-scoped dense path.

    Only generated content is stored - never the API key that produced it.
    """

    __tablename__ = "qa_pairs"

    qa_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doc_id: Mapped[str] = mapped_column(Text, nullable=False)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    section_id: Mapped[str] = mapped_column(Text, nullable=False)
    page: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str] = mapped_column(Text, nullable=False)
    # Question format. 'short_answer' pairs ground RAG answers; 'mcq' pairs are
    # directly consumable by a quiz product (options + correct option index).
    question_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="short_answer"
    )
    # MCQ only: the options in display order; answer_index points at the correct
    # one. NULL for short_answer pairs.
    options: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    answer_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_qa_pairs_doc_id", "doc_id"),
        Index("idx_qa_pairs_tenant_id", "tenant_id"),
    )


class QuizSession(Base):
    """A server-side quiz attempt over a document's MCQ dataset (STORY-042).

    The sampled question ids live only server-side so the correct answers are
    never part of the quiz-start payload; grading happens on submit against
    the recorded list. Sessions expire (a stale start cannot be submitted) and
    are purged with the document on erasure (derived content).
    """

    __tablename__ = "quiz_sessions"

    session_id: Mapped[str] = mapped_column(Text, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(Text, nullable=False)
    doc_id: Mapped[str] = mapped_column(Text, nullable=False)
    question_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    total: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[_dt.datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    completed_at: Mapped[_dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[_dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Attempt score, recorded when the session is graded; NULL until then.
    score: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        Index("idx_quiz_sessions_tenant_id", "tenant_id"),
        Index("idx_quiz_sessions_doc_id", "doc_id"),
    )
