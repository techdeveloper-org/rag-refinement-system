"""SQLAlchemy DocumentStore adapter over ``db.models`` (database-engineer-owned).

Implements the backend :class:`DocumentStore` Protocol against the PostgreSQL
structure store (``db.models.Document`` / ``Section`` / ``ErasureOutbox``). Every
query is parameterized by ``tenant_id`` so a read can never span tenants - the
row-level IDOR guard. ``get_document`` returns ``None`` for an unknown OR
tombstoned document so a DPDP erasure is immediately invisible.

The store uses the async SQLAlchemy engine; a session factory is built lazily
from ``Settings.database_url`` (12-factor, no hardcoded DSN) and reused across
calls. The DELETE path writes the erasure outbox inside the same transaction as
the tombstone (OAQ-2) so the reconciliation sweep can clean Qdrant. When the
database is unreachable the adapter raises :class:`DependencyUnavailable`, which
the API layer maps to a retryable 503 (ADV-002).
"""

from __future__ import annotations

import datetime as _dt
import logging

from db.models import (
    ERASURE_STORE_VALUES,
    Document,
    ErasureOutbox,
    QaPair,
    QuizSession,
    Section,
)
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.api.interfaces import (
    DependencyUnavailable,
    DocumentRecord,
    SectionRecord,
)

_logger = logging.getLogger(__name__)


def _to_document_record(row: Document) -> DocumentRecord:
    """Project a ``db.models.Document`` row onto the backend DocumentRecord.

    Args:
        row: The persisted document row.

    Returns:
        The boundary :class:`DocumentRecord` the API layer consumes.
    """
    return DocumentRecord(
        doc_id=row.doc_id,
        tenant_id=row.tenant_id,
        title=row.title,
        total_pages=row.total_pages,
        domain=row.domain,
        residency_region=row.residency_region,
        fallback_only=row.fallback_only,
        created_at=row.created_at.isoformat() if row.created_at is not None else "",
        pii_flags=dict(row.pii_flags or {}),
    )


def _to_section_record(row: Section) -> SectionRecord:
    """Project a ``db.models.Section`` row onto the backend SectionRecord.

    Args:
        row: The persisted section row.

    Returns:
        The boundary :class:`SectionRecord` (TOC entry) for the API layer.
    """
    return SectionRecord(
        section_id=row.section_id,
        tenant_id=row.tenant_id,
        title=row.title,
        level=row.level,
        page_start=row.page_start,
        page_end=row.page_end,
        summary=row.summary,
        pii_flags=dict(row.pii_flags or {}),
    )


class SqlAlchemyDocumentStore:
    """Tenant-scoped structure-store accessor backed by SQLAlchemy 2.0 async.

    Wraps an async session factory over ``db.models``. The factory is supplied by
    the composition root or constructed lazily from ``Settings.database_url`` so
    importing this module never opens a connection. Each public method runs in
    its own short-lived session; the tombstone path is transactional.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        """Bind the store to an async session factory.

        Args:
            session_factory: Factory yielding tenant-agnostic async sessions; the
                tenant filter is applied per query, not per session.
        """
        self._session_factory = session_factory

    @staticmethod
    def normalize_async_url(database_url: str) -> str:
        """Coerce a plain DSN into an async-driver DSN.

        The documented deployment contract (``.env.example``, ``docker-compose.yml``)
        supplies a plain ``postgresql://...`` DSN. With both ``psycopg2`` and
        ``asyncpg`` installed, SQLAlchemy resolves ``postgresql://`` to the
        synchronous psycopg2 dialect and ``create_async_engine`` then raises
        ``InvalidRequestError: the asyncio extension requires an async driver``,
        which made every API endpoint fail with 500 on a correctly configured
        stack. An explicit async driver in the URL is always honoured.

        Args:
            database_url: Any SQLAlchemy DSN, with or without an explicit driver.

        Returns:
            The DSN with an async driver: ``postgresql+asyncpg://`` for PostgreSQL
            and ``sqlite+aiosqlite://`` for SQLite.
        """
        if database_url.startswith("sqlite+"):
            return database_url
        if database_url.startswith("sqlite:"):
            return database_url.replace("sqlite:", "sqlite+aiosqlite:", 1)
        for prefix in ("postgresql+", "postgresql:"):
            if database_url.startswith(prefix):
                if prefix == "postgresql+":
                    return database_url
                return database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
        return database_url

    @classmethod
    def from_database_url(cls, database_url: str) -> SqlAlchemyDocumentStore:
        """Build a store from a PostgreSQL DSN (composition-root helper).

        Args:
            database_url: SQLAlchemy DSN; a plain ``postgresql://...`` URL is
                normalised to ``postgresql+asyncpg://...`` automatically.

        Returns:
            A store bound to a freshly created async engine/session factory.
        """
        database_url = cls.normalize_async_url(database_url)
        engine_kwargs: dict[str, object] = {"pool_pre_ping": True}
        if not database_url.startswith("sqlite"):
            engine_kwargs.update(
                pool_size=3,
                max_overflow=7,
                pool_timeout=30,
                pool_recycle=3600,
            )
        engine = create_async_engine(database_url, **engine_kwargs)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        return cls(factory)

    async def get_document(self, tenant_id: str, doc_id: str) -> DocumentRecord | None:
        """Fetch a document the tenant owns, or None if absent/tombstoned.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: Document identifier.

        Returns:
            The :class:`DocumentRecord`, or None when the tenant does not own a
            live (non-tombstoned) document with this id.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        stmt = select(Document).where(
            Document.doc_id == doc_id,
            Document.tenant_id == tenant_id,
            Document.tombstoned_at.is_(None),
        )
        try:
            async with self._session_factory() as session:
                row = (await session.execute(stmt)).scalar_one_or_none()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        return _to_document_record(row) if row is not None else None

    async def list_documents(
        self, tenant_id: str, page: int, page_size: int, domain: str | None
    ) -> tuple[list[DocumentRecord], int]:
        """Return a page of the tenant's documents and the total count.

        Both the COUNT and the page SELECT execute inside a single transaction so
        the total and the returned page are always consistent with the same
        snapshot. Raises ``ValueError`` when ``page_size`` is less than 1 to
        prevent degenerate pagination reaching SQLAlchemy.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            page: 1-based page number.
            page_size: Items per page; must be >= 1.
            domain: Optional domain filter.

        Returns:
            A tuple of (page of records, total count) for live documents only.

        Raises:
            ValueError: When ``page_size`` is less than 1.
            DependencyUnavailable: When the structure store is unreachable.
        """
        if page_size < 1:
            raise ValueError(f"page_size must be at least 1, got {page_size}")
        base = (
            Document.tenant_id == tenant_id,
            Document.tombstoned_at.is_(None),
        )
        filters = (*base, Document.domain == domain) if domain is not None else base
        count_stmt = select(func.count()).select_from(Document).where(*filters)
        page_stmt = (
            select(Document)
            .where(*filters)
            .order_by(Document.created_at, Document.doc_id)
            .offset(max(page - 1, 0) * page_size)
            .limit(page_size)
        )
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    total = (await session.execute(count_stmt)).scalar_one()
                    rows = (await session.execute(page_stmt)).scalars().all()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        return [_to_document_record(row) for row in rows], int(total)

    async def get_sections(self, tenant_id: str, doc_id: str) -> list[SectionRecord]:
        """Return the tenant's sections (TOC) for a document, ordered by page.

        Returns an empty list when the tenant does not own the document or the
        document has been tombstoned; callers must not distinguish between the
        two cases to avoid leaking tombstone state.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: Document identifier.

        Returns:
            The section records in page order, or an empty list when the tenant
            does not own a live (non-tombstoned) document with this id.

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        doc_stmt = select(Document.doc_id).where(
            Document.doc_id == doc_id,
            Document.tenant_id == tenant_id,
            Document.tombstoned_at.is_(None),
        )
        section_stmt = (
            select(Section)
            .where(Section.doc_id == doc_id, Section.tenant_id == tenant_id)
            .order_by(Section.page_start, Section.section_id)
        )
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    live_doc_id = (await session.execute(doc_stmt)).scalar_one_or_none()
                    if live_doc_id is None:
                        return []
            async with self._session_factory() as session:
                async with session.begin():
                    rows = (await session.execute(section_stmt)).scalars().all()
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc
        return [_to_section_record(row) for row in rows]

    async def tombstone_document(self, tenant_id: str, doc_id: str) -> bool:
        """Tombstone the document and enqueue the erasure outbox (OAQ-2).

        Sets ``tombstoned_at`` (making the row immediately invisible to reads)
        and inserts one ``ErasureOutbox`` row per downstream store inside a single
        transaction so the reconciliation sweep can clean Qdrant/object storage.

        Args:
            tenant_id: Owning tenant (IDOR guard).
            doc_id: Document identifier.

        Returns:
            True when an owned, live document was tombstoned; False when no such
            document exists for the tenant (idempotent second delete -> 404).

        Raises:
            DependencyUnavailable: When the structure store is unreachable.
        """
        stmt = (
            select(Document)
            .where(
                Document.doc_id == doc_id,
                Document.tenant_id == tenant_id,
                Document.tombstoned_at.is_(None),
            )
            .with_for_update()
        )
        try:
            async with self._session_factory() as session:
                async with session.begin():
                    row = (await session.execute(stmt)).scalar_one_or_none()
                    if row is None:
                        return False
                    row.tombstoned_at = _dt.datetime.now(_dt.UTC)
                    # The generated Q&A pairs are derived from the document's
                    # content, so DPDP erasure (FR-025) purges them in the same
                    # transaction as the tombstone - no deferred window.
                    await session.execute(
                        delete(QaPair).where(
                            QaPair.doc_id == doc_id,
                            QaPair.tenant_id == tenant_id,
                        )
                    )
                    # Quiz sessions are derived content too: a session whose
                    # questions were purged could never be graded honestly.
                    await session.execute(
                        delete(QuizSession).where(
                            QuizSession.doc_id == doc_id,
                            QuizSession.tenant_id == tenant_id,
                        )
                    )
                    for store in ERASURE_STORE_VALUES:
                        session.add(
                            ErasureOutbox(
                                doc_id=doc_id,
                                tenant_id=tenant_id,
                                store=store,
                                status="pending",
                            )
                        )
        except SQLAlchemyError as exc:
            raise DependencyUnavailable("structure store unreachable") from exc

        try:
            from router.graph import invalidate_toc_cache
            invalidate_toc_cache(doc_id)
        except ImportError:
            pass
        except Exception:
            _logger.warning("TOC cache invalidation failed for doc_id=%s", doc_id, exc_info=True)

        return True
