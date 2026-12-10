"""Production ingestion ports: SQLAlchemy section store + Qdrant vector store.

The ``ingestion`` pipeline reaches Postgres and Qdrant through its own synchronous
``SectionStore`` and ``VectorStore`` Protocols. These are the thin production
adapters the pipeline's docstrings reference: ``SqlAlchemySectionStore`` persists
documents + sections via ``db.models`` (idempotent on content hash), and
``QdrantVectorStore`` upserts chunk points keyed by their deterministic id.

Both are synchronous because the pipeline is synchronous; the backend runs the
pipeline in a worker thread (see ``PipelineIngestor``). Connection details resolve
from the environment (``DATABASE_URL`` / ``QDRANT_URL``); no DSN or key is
hardcoded. These adapters only touch the network when the live ingestor provider
is actually invoked, so importing this module requires no live services.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

from db.models import Document, QaPair, QuizSession, Section
from sqlalchemy import create_engine, delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.interfaces import DependencyUnavailable, RetrievedPassage
from backend.app.errors import ProblemException
from ingestion.embedder import Embedder
from ingestion.pipeline import SectionRow
from ingestion.qa_dataset import QA_POINT_KIND, QaPairRow


def _point_uuid(chunk_id: str) -> str:
    """Map a canonical chunk id to the UUID Qdrant requires for point ids.

    Chunk ids are 64-character SHA-256 hex digests (``ingestion.chunker._chunk_id``),
    which Qdrant does NOT accept as point ids: the server only allows UUID or
    unsigned-integer ids and rejects anything else with HTTP 400, so the whole
    ingestion -> Qdrant path failed against a real server even though the fake
    stores used in unit tests accepted the raw string. The mapping is a
    deterministic UUIDv5 of the chunk id, so re-ingesting identical content

    reproduces identical point ids (idempotent upsert) and the canonical
    ``chunk_id`` continues to be carried in the payload exactly as before.

    Args:
        chunk_id: The canonical chunk id (any string).

    Returns:
        A UUID string suitable as a Qdrant point id.
    """
    return str(uuid.uuid5(_POINT_ID_NAMESPACE, chunk_id))


_POINT_ID_NAMESPACE = uuid.UUID("1d6f6c2a-3c4b-4f2e-9a67-5b8f0d2e7c31")
"""Stable namespace for the deterministic chunk-id -> point-id mapping."""


class SqlAlchemySectionStore:
    """Synchronous Postgres section store over ``db.models`` (idempotent).

    Implements the pipeline's ``SectionStore`` Protocol: content-hash dedup lookup,
    document upsert, and full section replacement, all tenant-stamped. Each method
    runs in its own short-lived session.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        """Bind the store to a synchronous session factory.

        Args:
            session_factory: Factory yielding synchronous ORM sessions.
        """
        self._session_factory = session_factory

    @classmethod
    def from_database_url(cls, database_url: str) -> SqlAlchemySectionStore:
        """Build a section store from a synchronous PostgreSQL DSN.

        Args:
            database_url: SQLAlchemy DSN (e.g. ``postgresql+psycopg://...``).

        Returns:
            A store bound to a freshly created engine/session factory.
        """
        engine_kwargs: dict[str, object] = {"pool_pre_ping": True}
        if not database_url.startswith("sqlite"):
            engine_kwargs.update(
                pool_size=2,
                max_overflow=3,
                pool_timeout=30,
                pool_recycle=3600,
            )
        engine = create_engine(database_url, **engine_kwargs)
        factory = sessionmaker(engine, expire_on_commit=False)
        return cls(factory)

    def find_doc_id_by_hash(self, tenant_id: str, content_hash_value: str) -> str | None:
        """Return an existing ``doc_id`` for this tenant + content hash, or None.

        Args:
            tenant_id: Owning tenant.
            content_hash_value: SHA-256 content hash of the upload.

        Returns:
            The existing document id for an identical prior upload, else None.
        """
        stmt = select(Document.doc_id).where(
            Document.tenant_id == tenant_id,
            Document.content_hash == content_hash_value,
            Document.tombstoned_at.is_(None),
        )
        try:
            with self._session_factory() as session:
                return session.execute(stmt).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def erasure_generation(self, tenant_id: str, content_hash_value: str) -> int:
        """Count tombstoned generations for this tenant + content hash.

        Used to derive a fresh, still-deterministic ``doc_<digest>g<n>`` id when a
        tenant re-uploads content whose previous incarnation was DPDP-erased: the
        tombstone can never be resurrected (409 guard), so the re-ingest maps to
        the next generation instead of dead-ending (prodtest finding F2).

        Args:
            tenant_id: Owning tenant.
            content_hash_value: SHA-256 content hash of the upload.

        Returns:
            The number of tombstoned rows sharing this tenant + content hash
            (0 when the content was never erased).
        """
        stmt = (
            select(func.count())
            .select_from(Document)
            .where(
                Document.tenant_id == tenant_id,
                Document.content_hash == content_hash_value,
                Document.tombstoned_at.is_not(None),
            )
        )
        try:
            with self._session_factory() as session:
                return int(session.execute(stmt).scalar_one())
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def replace_qa_pairs(self, tenant_id: str, doc_id: str, rows: list[QaPairRow]) -> int:
        """Replace all generated Q&A pairs for one document (STORY-039).

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            doc_id: Owning document.
            rows: The freshly generated pairs.

        Returns:
            The number of rows persisted.

        Raises:
            DependencyUnavailable: When the structure store cannot be reached.
        """
        try:
            with self._session_factory() as session:
                with session.begin():
                    session.execute(
                        delete(QaPair).where(
                            QaPair.tenant_id == tenant_id,
                            QaPair.doc_id == doc_id,
                        )
                    )
                    if rows:
                        session.execute(
                            insert(QaPair),
                            [
                                {
                                    "qa_id": row.qa_id,
                                    "doc_id": doc_id,
                                    "tenant_id": tenant_id,
                                    "section_id": row.section_id,
                                    "page": row.page,
                                    "question": row.question,
                                    "answer": row.answer,
                                    "question_type": row.question_type,
                                    "options": list(row.options) if row.options else None,
                                    "answer_index": row.answer_index,
                                }
                                for row in rows
                            ],
                        )
            return len(rows)
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def qa_pair_counts(self, tenant_id: str, doc_ids: list[str]) -> dict[str, int]:
        """Count generated Q&A pairs per document in one grouped query.

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            doc_ids: Documents to count.

        Returns:
            A ``doc_id -> pair count`` map; absent ids count as zero.

        Raises:
            DependencyUnavailable: When the structure store cannot be reached.
        """
        if not doc_ids:
            return {}
        stmt = (
            select(QaPair.doc_id, func.count())
            .where(
                QaPair.tenant_id == tenant_id,
                QaPair.doc_id.in_(doc_ids),
            )
            .group_by(QaPair.doc_id)
        )
        try:
            with self._session_factory() as session:
                return {
                    str(doc_id): int(count)
                    for doc_id, count in session.execute(stmt).all()
                }
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def list_qa_pairs(
        self, tenant_id: str, doc_id: str, *, limit: int = 200, offset: int = 0
    ) -> list[QaPairRow]:
        """List a document's generated Q&A pairs (display/export surface).

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            doc_id: Owning document.
            limit: Page size ceiling.
            offset: Page offset.

        Returns:
            The pairs ordered by page then insertion id.

        Raises:
            DependencyUnavailable: When the structure store cannot be reached.
        """
        stmt = (
            select(QaPair)
            .where(
                QaPair.tenant_id == tenant_id,
                QaPair.doc_id == doc_id,
            )
            .order_by(QaPair.page, QaPair.qa_id)
            .limit(limit)
            .offset(offset)
        )
        try:
            with self._session_factory() as session:
                rows = session.execute(stmt).scalars().all()
                return [
                    QaPairRow(
                        qa_id=row.qa_id,
                        doc_id=row.doc_id,
                        tenant_id=row.tenant_id,
                        section_id=row.section_id,
                        page=row.page,
                        question=row.question,
                        answer=row.answer,
                        question_type=row.question_type,
                        options=tuple(row.options) if row.options is not None else None,
                        answer_index=row.answer_index,
                    )
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def load_toc(self, tenant_id: str, doc_id: str) -> tuple[list[SectionRow], int]:
        """Load the persisted TOC + page count for an existing document.

        Restores the structure on the idempotent re-upload (dedup) path so a 200
        response carries the same ``toc``/``total_pages`` as the original ingest
        instead of an empty structure.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: The existing document id.

        Returns:
            ``(section_rows_in_page_order, total_pages)``; ``([], 0)`` when the
            tenant does not own the document.
        """
        doc_stmt = select(Document.total_pages).where(
            Document.doc_id == doc_id,
            Document.tenant_id == tenant_id,
            Document.tombstoned_at.is_(None),
        )
        rows_stmt = (
            select(Section)
            .where(Section.doc_id == doc_id, Section.tenant_id == tenant_id)
            .order_by(Section.page_start, Section.page_end, Section.section_id)
        )
        try:
            with self._session_factory() as session:
                total_pages = session.execute(doc_stmt).scalar_one_or_none()
                if total_pages is None:
                    return [], 0
                rows = [
                    SectionRow(
                        section_id=section.section_id,
                        doc_id=section.doc_id,
                        tenant_id=section.tenant_id,
                        # db.models.Section.title is nullable, but ingestion always
                        # writes a title; coerce a legacy NULL to "" to honour the
                        # SectionRow contract instead of crashing the read path.
                        title=section.title or "",
                        level=section.level,
                        page_start=section.page_start,
                        page_end=section.page_end,
                        summary=getattr(section, "summary", None),
                    )
                    for section in session.execute(rows_stmt).scalars()
                ]
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        return rows, int(total_pages)

    def upsert_document(
        self,
        doc_id: str,
        tenant_id: str,
        title: str | None,
        domain: str | None,
        total_pages: int,
        content_hash_value: str | None,
        ingest_status: str,
        fallback_only: bool,
        residency_region: str = "GLOBAL",
    ) -> None:
        """Create or update the document row (tenant-scoped).

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant.
            title: Optional title.
            domain: Optional domain.
            total_pages: Page count.
            content_hash_value: Content hash (None in no-retention mode).
            ingest_status: One of ``db.models.INGEST_STATUS_VALUES``.
            fallback_only: True when no structure was detected (Scenario C).
            residency_region: DPDP data-residency region (FR-028); defaults to GLOBAL.
        """
        try:
            with self._session_factory() as session, session.begin():
                row = session.scalar(
                    select(Document).where(
                        Document.doc_id == doc_id, Document.tenant_id == tenant_id
                    ).with_for_update()
                )
                if row is None:
                    row = Document(doc_id=doc_id, tenant_id=tenant_id)
                    session.add(row)
                if row.tombstoned_at is not None:
                    raise ProblemException(
                        status_code=409,
                        code="DOCUMENT_CONFLICT",
                        title="Conflict",
                        detail=f"Cannot resurrect tombstoned document doc_id={doc_id!r}",
                        problem_type="document-conflict",
                    )
                row.title = title
                row.domain = domain
                row.total_pages = total_pages
                row.content_hash = content_hash_value
                row.ingest_status = ingest_status
                row.fallback_only = fallback_only
                row.residency_region = residency_region
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def replace_sections(self, tenant_id: str, doc_id: str, rows: list[SectionRow]) -> int:
        """Replace all sections for ``doc_id`` with ``rows`` (idempotent).

        **Caller contract:** When ``rows`` is empty this method returns 0
        without deleting existing sections. Callers that need to clear
        sections as part of a re-ingest cycle must use
        :meth:`upsert_document_and_replace_sections`, which unconditionally
        deletes before inserting.

        Args:
            tenant_id: Owning tenant (cross-tenant delete guard).
            doc_id: Document whose sections are replaced.
            rows: New section rows.

        Returns:
            The number of section rows written.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        if not rows:
            return 0
        try:
            with self._session_factory() as session, session.begin():
                session.execute(
                    delete(Section).where(
                        Section.doc_id == doc_id,
                        Section.tenant_id == tenant_id,
                    )
                )
                session.execute(
                    insert(Section),
                    [
                        {
                            "section_id": row.section_id,
                            "doc_id": row.doc_id,
                            "tenant_id": row.tenant_id,
                            "title": row.title,
                            "level": row.level,
                            "page_start": row.page_start,
                            "page_end": row.page_end,
                            "summary": None,
                            "pii_flags": {},
                        }
                        for row in rows
                    ],
                )
                return len(rows)
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def upsert_document_and_replace_sections(
        self,
        doc_id: str,
        tenant_id: str,
        title: str | None,
        domain: str | None,
        total_pages: int,
        content_hash_value: str | None,
        ingest_status: str,
        fallback_only: bool,
        rows: list[SectionRow],
        residency_region: str = "GLOBAL",
    ) -> int:
        """Atomically upsert the document row and replace its sections in one transaction.

        Combines :meth:`upsert_document` and :meth:`replace_sections` in a single
        database transaction so a partial failure cannot leave a document row without
        matching section rows (or vice versa).

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant (IDOR guard on both document and section delete).
            title: Optional title.
            domain: Optional domain.
            total_pages: Page count.
            content_hash_value: Content hash (None in no-retention mode).
            ingest_status: One of ``db.models.INGEST_STATUS_VALUES``.
            fallback_only: True when no structure was detected (Scenario C).
            rows: New section rows to persist (may be empty for fallback-only docs).
            residency_region: DPDP data-residency region (FR-028); defaults to GLOBAL.

        Returns:
            The number of section rows written.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        try:
            with self._session_factory() as session, session.begin():
                doc_row = session.scalar(
                    select(Document).where(
                        Document.doc_id == doc_id, Document.tenant_id == tenant_id
                    ).with_for_update()
                )
                if doc_row is None:
                    doc_row = Document(doc_id=doc_id, tenant_id=tenant_id)
                    session.add(doc_row)
                if doc_row.tombstoned_at is not None:
                    raise ProblemException(
                        status_code=409,
                        code="DOCUMENT_CONFLICT",
                        title="Conflict",
                        detail=f"Cannot resurrect tombstoned document doc_id={doc_id!r}",
                        problem_type="document-conflict",
                    )
                doc_row.title = title
                doc_row.domain = domain
                doc_row.total_pages = total_pages
                doc_row.content_hash = content_hash_value
                doc_row.ingest_status = ingest_status
                doc_row.fallback_only = fallback_only
                doc_row.residency_region = residency_region

                session.execute(
                    delete(Section).where(
                        Section.doc_id == doc_id,
                        Section.tenant_id == tenant_id,
                    )
                )
                if rows:
                    session.execute(
                        insert(Section),
                        [
                            {
                                "section_id": row.section_id,
                                "doc_id": row.doc_id,
                                "tenant_id": row.tenant_id,
                                "title": row.title,
                                "level": row.level,
                                "page_start": row.page_start,
                                "page_end": row.page_end,
                                # Deterministic extractive summary derived at
                                # ingest (FR-005/FR-012): the router's TOC digest
                                # needs section text to match paraphrased queries
                                # like "two RAG formulations" -> "2 Methods".
                                "summary": getattr(row, "summary", None),
                                "pii_flags": {},
                            }
                            for row in rows
                        ],
                    )
                return len(rows)
        except IntegrityError as exc:
            # A constraint violation means the pipeline produced structurally
            # invalid rows (e.g. a zero-page document) - a client-data problem,
            # NOT a store outage. Mapping it to DependencyUnavailable surfaced a
            # misleading 503 "structure store unreachable" (prodtest finding F4).
            raise ProblemException(
                status_code=422,
                code="DOCUMENT_STRUCTURE_INVALID",
                title="Unprocessable Content",
                detail="document structure rejected by the structure store: "
                f"{exc.orig}",
            ) from exc
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def update_residency_region(self, doc_id: str, tenant_id: str, residency_region: str) -> None:
        """Update the residency_region for a document (DPDP FR-028).

        Called after ingestion completes to stamp the DPDP data-residency region
        requested by the caller, which the synchronous pipeline cannot persist
        because IngestInput has no residency field.

        Args:
            doc_id: Document primary key.
            tenant_id: Owning tenant (IDOR guard).
            residency_region: One of IN, EU, US, GLOBAL.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        stmt = select(Document).where(
            Document.doc_id == doc_id,
            Document.tenant_id == tenant_id,
            Document.tombstoned_at.is_(None),
        )
        try:
            with self._session_factory() as session, session.begin():
                row = session.scalar(stmt)
                if row is not None:
                    row.residency_region = residency_region
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc


class QdrantVectorStore:
    """Synchronous Qdrant chunk-point store (idempotent on deterministic ids).

    Implements the pipeline's ``VectorStore`` Protocol. The Qdrant client is built
    lazily from ``QDRANT_URL`` so importing this module needs no live Qdrant.
    """

    def __init__(
        self,
        client: object | None = None,
        url: str | None = None,
        local_path: str | None = None,
    ) -> None:
        """Initialize the vector store.

        Args:
            client: Optional pre-built ``qdrant_client.QdrantClient``; constructed
                lazily when omitted.
            url: Explicit Qdrant endpoint. Passed by the composition root from
                application settings so a ``QDRANT_URL`` supplied only through the
                ``.env`` file (not the process environment) still reaches the
                client - otherwise ingestion fails with "QDRANT_URL is not set"
                on a correctly configured stack.
            local_path: Explicit embedded-storage directory (zero-dependency mode).
        """
        self._client = client
        self._url = url
        self._local_path = local_path
        self._client_lock = threading.Lock()

    def _ensure_client(self) -> object:
        """Lazily construct the Qdrant client from ``QDRANT_URL`` (thread-safe).

        Uses double-checked locking so concurrent ingestion threads do not race
        to create multiple client instances.

        Returns:
            The Qdrant client instance.
        """
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    from db.qdrant_bootstrap import get_client

                    self._client = get_client(self._url, self._local_path)
        return self._client

    def upsert_points(self, points: list[dict[str, Any]]) -> int:
        """Upsert chunk points (deterministic ids make this idempotent).

        Args:
            points: Each a dict with ``id``, ``vector`` and ``payload`` keys.

        Returns:
            The number of points upserted.
        """
        if not points:
            return 0
        from db.qdrant_bootstrap import COLLECTION_NAME
        from qdrant_client import models as qm

        client = self._ensure_client()
        structs = [
            qm.PointStruct(
                id=_point_uuid(str(point["id"])),
                vector=point["vector"],
                payload=point["payload"],
            )
            for point in points
        ]
        result = client.upsert(collection_name=COLLECTION_NAME, points=structs)  # type: ignore[attr-defined]
        if hasattr(result, "status") and result.status != qm.UpdateStatus.COMPLETED:
            raise DependencyUnavailable(
                f"Qdrant upsert did not complete; status={result.status}"
            )
        return len(points)

    def delete_points_for_doc(self, doc_id: str, tenant_id: str | None = None) -> None:
        """Delete all Qdrant points whose payload ``doc_id`` matches ``doc_id``.

        Used as a compensating rollback when a Postgres commit succeeds but a
        subsequent Qdrant upsert fails, and by the erasure sweep to remove a
        tombstoned document's vectors (OAQ-2). The deletion is best-effort;
        callers must not rely on it for correctness since re-ingest via
        deterministic point ids is idempotent.

        Args:
            doc_id: The document id whose chunk points should be deleted.
            tenant_id: Optional additional payload filter (defense in depth;
                ``doc_id`` is already globally unique).
        """
        from db.qdrant_bootstrap import COLLECTION_NAME
        from qdrant_client import models as qm

        must: list[qm.Condition] = [
            qm.FieldCondition(key="doc_id", match=qm.MatchValue(value=doc_id))
        ]
        if tenant_id:
            must.append(
                qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=tenant_id))
            )
        client = self._ensure_client()
        client.delete(  # type: ignore[attr-defined]
            collection_name=COLLECTION_NAME,
            points_selector=qm.FilterSelector(filter=qm.Filter(must=must)),
        )


class NullRetriever:
    """Retriever that returns no passages (graceful degradation, NFR-013).

    Used when no vector store is configured (e.g. unit-test runs, or a deployment
    that only consumes the routing-only ``POST /v1/route`` contract). The answer
    path then falls back to routing-scope-only generation instead of failing.
    """

    def retrieve(
        self,
        *,
        tenant_id: str,
        query: str,
        section_ids: list[str],
        doc_ids: list[str],
        top_k: int = 6,
        rerank: bool = False,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Return an empty passage list; the scope is unavailable, not an error."""
        return []


class QdrantChunkRetriever:
    """Targeted retrieval over Qdrant chunks (FR-006).

    Scopes every ANN search to ``tenant_id = caller`` AND the router-selected
    ``section_id`` set, which is the whole point of the product: retrieval runs
    only inside the section scope the router approved. When the router returns no
    sections (its documented fallback), the scope degrades to the requested
    document ids - full-document RAG for that document only (NFR-013) - and never
    to the tenant corpus (the OAQ-5 IDOR rule). A request with neither sections
    nor documents returns no passages.
    """

    def __init__(
        self,
        embedder: Embedder,
        client: object | None = None,
        url: str | None = None,
        local_path: str | None = None,
    ) -> None:
        """Initialize the retriever.

        Args:
            embedder: Any object exposing ``embed(texts) -> list[list[float]]``
                (the same adapter the ingestion pipeline used, so query and
                chunk vectors share a space).
            client: Optional pre-built Qdrant client; built lazily when omitted.
            url: Explicit Qdrant endpoint from application settings.
            local_path: Explicit embedded-storage directory (zero-dependency mode).
        """
        self._embedder = embedder
        self._client = client
        self._url = url
        self._local_path = local_path
        self._client_lock = threading.Lock()

    def _ensure_client(self) -> object:
        """Lazily construct the Qdrant client from ``QDRANT_URL`` (thread-safe).

        Returns:
            The Qdrant client instance.
        """
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    from db.qdrant_bootstrap import get_client

                    self._client = get_client(self._url, self._local_path)
        return self._client

    @staticmethod
    def _scope_filter(
        tenant_id: str, section_ids: list[str], doc_ids: list[str]
    ) -> object | None:
        """Build the tenant + scope filter, or None when there is no safe scope.

        Args:
            tenant_id: Caller tenant (mandatory IDOR guard).
            section_ids: Router-selected sections (may be empty on fallback).
            doc_ids: Requested documents (used when no sections routed).

        Returns:
            A Qdrant ``Filter``, or ``None`` when the request has no usable scope.
        """
        from qdrant_client import models as qm

        if not tenant_id or not tenant_id.strip():
            raise ValueError("tenant_id is mandatory and must not be blank (IDOR guard).")
        must: list[qm.Condition] = [
            qm.FieldCondition(key="tenant_id", match=qm.MatchValue(value=tenant_id))
        ]
        if section_ids:
            must.append(
                qm.FieldCondition(
                    key="section_id", match=qm.MatchAny(any=list(section_ids))
                )
            )
        elif doc_ids:
            must.append(
                qm.FieldCondition(key="doc_id", match=qm.MatchAny(any=list(doc_ids)))
            )
        else:
            return None
        return qm.Filter(must=must)

    def retrieve(
        self,
        *,
        tenant_id: str,
        query: str,
        section_ids: list[str],
        doc_ids: list[str],
        top_k: int = 6,
        rerank: bool = False,
        section_titles: dict[str, str] | None = None,
    ) -> list[RetrievedPassage]:
        """Return the highest-scoring chunks inside the routed scope.

        Note: this dense-only adapter predates hybrid retrieval; production uses
        :class:`backend.app.adapters.retrieval.HybridRetriever`, which honours
        ``rerank``/``section_titles``. The kwargs are accepted here for Protocol
        compatibility and ignored.

        Args:
            tenant_id: Caller tenant (IDOR guard; never optional).
            query: The user's question, embedded with the ingestion embedder.
            section_ids: Router-selected sections to scope the search to.
            doc_ids: Requested documents (fallback scope when no section routed).
            top_k: Maximum number of passages to return.

        Returns:
            Passages ordered by descending similarity; empty when there is no
            safe scope or nothing matched.

        Raises:
            ValueError: When ``tenant_id`` is blank.
            DependencyUnavailable: When Qdrant cannot be reached.
        """
        query_filter = self._scope_filter(tenant_id, section_ids, doc_ids)
        if query_filter is None or top_k <= 0:
            return []
        vector = self._embedder.embed([query])[0]
        from db.qdrant_bootstrap import COLLECTION_NAME

        client = self._ensure_client()
        try:
            if hasattr(client, "query_points"):
                response = client.query_points(
                    collection_name=COLLECTION_NAME,
                    query=vector,
                    query_filter=query_filter,
                    limit=top_k,
                    with_payload=True,
                )
                hits = list(getattr(response, "points", []) or [])
            else:  # pragma: no cover - legacy client API
                hits = list(
                    client.search(  # type: ignore[attr-defined]
                        collection_name=COLLECTION_NAME,
                        query_vector=vector,
                        query_filter=query_filter,
                        limit=top_k,
                        with_payload=True,
                    )
                )
        except Exception as exc:  # noqa: BLE001 - normalized to the port's error type
            raise DependencyUnavailable(
                f"vector store unreachable: {type(exc).__name__}"
            ) from exc

        passages: list[RetrievedPassage] = []
        for hit in hits:
            payload = dict(getattr(hit, "payload", None) or {})
            text = payload.get("text")
            if payload.get("kind") == QA_POINT_KIND:
                # A Q&A point exists so a question-shaped query retrieves the
                # stored study item; its ``text`` is the generated QUESTION. Only
                # the answer is document content, so a generated answer must quote
                # that - otherwise the reply reads like it is citing the quiz
                # instead of the source document.
                answer = payload.get("answer")
                if isinstance(answer, str) and answer.strip():
                    text = answer
            if not isinstance(text, str) or not text.strip():
                # Legacy points ingested before the payload carried text cannot
                # ground an answer; skip them rather than emitting empty evidence.
                continue
            passages.append(
                RetrievedPassage(
                    chunk_id=str(payload.get("chunk_id", getattr(hit, "id", ""))),
                    section_id=str(payload.get("section_id", "")),
                    doc_id=str(payload.get("doc_id", "")),
                    page=int(payload.get("page", 0) or 0),
                    text=text,
                    score=float(getattr(hit, "score", 0.0) or 0.0),
                )
            )
        return passages


class QuizSessionStore:
    """Durable quiz sessions over a document's MCQ dataset (STORY-042).

    The sampled question ids are recorded server-side at quiz start, so the
    correct answers never travel to the client before submission and grading
    is server-side. Sessions expire; grading a completed or expired session is
    rejected. Sessions are purged with the document on erasure.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    @classmethod
    def from_database_url(cls, database_url: str) -> QuizSessionStore:
        """Build a quiz session store from a synchronous PostgreSQL DSN."""
        engine_kwargs: dict[str, object] = {"pool_pre_ping": True}
        if not database_url.startswith("sqlite"):
            engine_kwargs.update(
                pool_size=2,
                max_overflow=3,
                pool_timeout=30,
                pool_recycle=3600,
            )
        engine = create_engine(database_url, **engine_kwargs)
        factory = sessionmaker(engine, expire_on_commit=False)
        return cls(factory)

    def create_session(
        self, tenant_id: str, doc_id: str, question_ids: list[str], ttl_seconds: int
    ) -> str:
        """Record a new quiz session and return its id.

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            doc_id: The quizzed document.
            question_ids: The sampled qa_ids, in quiz order.
            ttl_seconds: How long the session stays submittable.

        Returns:
            The fresh session id.
        """
        import datetime as _dt

        session_id = f"quiz_{uuid.uuid4().hex}"
        now = _dt.datetime.now(_dt.UTC)
        stmt = insert(QuizSession).values(
            session_id=session_id,
            tenant_id=tenant_id,
            doc_id=doc_id,
            question_ids=question_ids,
            total=len(question_ids),
            created_at=now,
            expires_at=now + _dt.timedelta(seconds=ttl_seconds),
        )
        try:
            with self._session_factory() as session:
                session.execute(stmt)
                session.commit()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        return session_id

    def load_session(
        self, tenant_id: str, session_id: str
    ) -> tuple[str, list[str], bool, bool]:
        """Load a session's doc, question ids and state (tenant-scoped).

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            session_id: The session to load.

        Returns:
            ``(doc_id, question_ids, completed, expired)``; the tuple is
            ``("", [], False, False)`` when the session does not exist for the
            tenant (cross-tenant lookups resolve as missing, not a leak).
        """
        import datetime as _dt

        stmt = select(QuizSession).where(
            QuizSession.tenant_id == tenant_id,
            QuizSession.session_id == session_id,
        )
        try:
            with self._session_factory() as session:
                row = session.execute(stmt).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        if row is None:
            return "", [], False, False
        completed = row.completed_at is not None
        # SQLite (the local stack) returns naive datetimes; Postgres returns
        # aware ones. Normalize before comparing so both behave identically.
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=_dt.UTC)
        expired = expires_at <= _dt.datetime.now(_dt.UTC)
        ids = [str(qid) for qid in row.question_ids]
        return row.doc_id, ids, completed, expired

    def complete_session(
        self, tenant_id: str, session_id: str, score: int | None = None
    ) -> None:
        """Mark a session completed, recording its attempt score.

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            session_id: The graded session.
            score: The attempt's correct-answer count; NULL when the session is
                completed without a grade (defensive path).
        """
        import datetime as _dt

        stmt = (
            update(QuizSession)
            .where(
                QuizSession.tenant_id == tenant_id,
                QuizSession.session_id == session_id,
            )
            .values(
                completed_at=_dt.datetime.now(_dt.UTC),
                score=score,
            )
        )
        try:
            with self._session_factory() as session:
                session.execute(stmt)
                session.commit()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

    def list_completed_sessions(
        self, tenant_id: str, doc_id: str, *, limit: int = 20
    ) -> list[dict[str, object]]:
        """List a document's graded quiz attempts, newest first.

        Args:
            tenant_id: Owning tenant (IDOR isolation key).
            doc_id: The quizzed document.
            limit: Page size ceiling.

        Returns:
            Attempt dicts (``session_id, score, total, created_at``) ordered
            newest first; empty when the tenant does not own the document.
        """
        stmt = (
            select(
                QuizSession.session_id,
                QuizSession.score,
                QuizSession.total,
                QuizSession.created_at,
            )
            .where(
                QuizSession.tenant_id == tenant_id,
                QuizSession.doc_id == doc_id,
                QuizSession.completed_at.is_not(None),
            )
            .order_by(QuizSession.created_at.desc(), QuizSession.session_id.desc())
            .limit(limit)
        )
        try:
            with self._session_factory() as session:
                rows = session.execute(stmt).all()
                return [
                    {
                        "session_id": row.session_id,
                        "score": row.score,
                        "total": row.total,
                        "created_at": row.created_at,
                    }
                    for row in rows
                ]
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
