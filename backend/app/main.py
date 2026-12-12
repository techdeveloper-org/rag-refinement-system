"""FastAPI application factory for the RAG Refinement System backend.

Builds the real ASGI application: the liveness/readiness probe router
(NFR-009, ADR-5), the /v1 routing, answer, and document/compliance routers
(openapi.yaml), the ``/metrics`` observability surface (PRD Sec. 21), and the
RFC-7807 exception handlers. LangSmith tracing is configured from the
environment at construction time. The factory is side-effect free with respect
to external dependencies so it can be imported by the test suite and run
without credentials.

Notes on test isolation: ``configure_tracing()`` accepts an injectable
``environ`` dict so tests can pass their own environment without mutating
``os.environ`` as a side effect of ``create_app()`` (issue #219).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session, sessionmaker

from backend.app.api.answer import router as answer_router
from backend.app.api.documents import router as documents_router
from backend.app.api.observability import router as observability_router
from backend.app.api.routing import router as routing_router
from backend.app.errors import register_exception_handlers
from backend.app.health import router as health_router

_logger = logging.getLogger(__name__)


def _sync_session_factory_for_sweep() -> sessionmaker[Session] | None:
    """Build the synchronous session factory for the erasure sweep (OAQ-2).

    Returns:
        A SQLAlchemy sessionmaker bound to the sync database URL, or None when
        no sync URL is configured (the sweeper then stays disabled).
    """
    from backend.app.settings import get_settings

    settings = get_settings()
    sync_url = settings.database_sync_url
    if not sync_url and settings.database_url:
        from sqlalchemy.engine.url import make_url

        sync_url = str(make_url(settings.database_url).set(drivername="postgresql+psycopg"))
    if not sync_url:
        return None
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(sync_url, pool_pre_ping=True)
    return sessionmaker(engine, expire_on_commit=False)


def _vector_delete_for_sweep() -> Callable[[str, str], None]:
    """Build the vector-store delete callable for the erasure sweep.

    Returns:
        A ``(doc_id, tenant_id) -> None`` callable backed by QdrantVectorStore,
        or a no-op when Qdrant is not configured (embedded/local only).
    """
    from backend.app.adapters.stores import QdrantVectorStore
    from backend.app.settings import get_settings

    settings = get_settings()
    if not settings.qdrant_url and not settings.qdrant_local_path:

        def _noop(doc_id: str, tenant_id: str) -> None:
            return None

        return _noop

    store = QdrantVectorStore(
        url=settings.qdrant_url,
        local_path=settings.qdrant_local_path,
    )
    return store.delete_points_for_doc


from backend.app.productization.tracing import configure_tracing  # noqa: E402
from backend.app.settings import get_settings  # noqa: E402

_logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Manage application startup and shutdown lifecycle.

    On startup no eager initialisation is performed - heavyweight singletons
    (SQLAlchemy engine, Qdrant client, etc.) are created lazily on first
    request so the process starts quickly and without requiring credentials in
    the test environment.

    On shutdown, the SQLAlchemy async engine pool is disposed so that all
    pooled connections are cleanly closed before the process exits (issues
    #157, #203).

    Args:
        _app: The FastAPI application instance (unused).

    Yields:
        Control to the running application.
    """
    # Erasure reconciliation sweep (OAQ-2, DPDP FR-025): drain pending outbox
    # rows so a tombstoned document's vectors and residual rows are actually
    # deleted, not just made invisible. Interval 0 disables (external worker).
    sweep_task: asyncio.Task[None] | None = None
    try:
        settings = get_settings()
        if settings.erasure_sweep_interval_seconds > 0:
            from backend.app.productization.erasure_sweep import run_sweeper_forever

            session_factory = _sync_session_factory_for_sweep()
            if session_factory is not None:
                sweep_task = asyncio.create_task(
                    run_sweeper_forever(
                        session_factory,
                        _vector_delete_for_sweep(),
                        settings.erasure_sweep_interval_seconds,
                        object_store_mode=settings.erasure_object_store_mode,
                    )
                )
    except Exception:  # noqa: BLE001 - startup must not fail without a store
        _logger.warning(
            "erasure sweeper not started (store unavailable at startup)", exc_info=True
        )
    yield
    if sweep_task is not None:
        sweep_task.cancel()
        try:
            await sweep_task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown best-effort
            _logger.debug("erasure sweeper stopped")
    try:
        from backend.app.api.dependencies import _dispose_engines

        await _dispose_engines()
    except Exception:
        _logger.debug("Engine disposal skipped (engines may not have been initialised).")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application instance.

    Returns:
        A FastAPI app with the health/readiness, routing, answer, and document
        routers mounted and the RFC-7807 exception handlers registered.
    """
    settings = get_settings()
    configure_tracing()
    # Production posture: the interactive docs and the machine-readable OpenAPI
    # schema are an information-disclosure surface (route inventory, field
    # names, error shapes) with no production value once clients are built, so
    # APP_ENV=production turns them off.
    production = settings.app_env == "production"
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description="TOC-routed retrieval layer backend.",
        lifespan=_lifespan,
        docs_url=None if production else "/docs",
        redoc_url=None if production else "/redoc",
        openapi_url=None if production else "/openapi.json",
    )
    # When CORS is configured with a wildcard origin ("*"), modern browsers
    # reject responses that also carry Access-Control-Allow-Credentials: true
    # (the combination is forbidden by the Fetch spec).  Disable the
    # credentials header automatically when the wildcard is present so that
    # development environments work without manual configuration (issue #147).
    allow_credentials = "*" not in settings.cors_allowed_origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(observability_router)
    app.include_router(routing_router)
    app.include_router(answer_router)
    app.include_router(documents_router)
    # SaaS surfaces (additive under /v1; see docs/saas/DECISIONS.md).
    from backend.app.api.accounts import router as accounts_router
    from backend.app.api.billing import router as billing_router
    from backend.app.api.collections import router as collections_router
    from backend.app.api.jobs import router as jobs_router
    from backend.app.metering.middleware import MeteringMiddleware

    app.include_router(accounts_router)
    app.include_router(billing_router)
    app.include_router(collections_router)
    app.include_router(jobs_router)
    app.add_middleware(MeteringMiddleware)
    return app


app = create_app()
