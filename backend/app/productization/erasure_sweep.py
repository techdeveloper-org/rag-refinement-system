"""Erasure reconciliation sweep (OAQ-2, DPDP FR-025).

``DELETE /v1/documents/{id}`` tombstones the document and writes one
``erasure_outbox`` row per ``(doc_id, store)`` inside the same transaction, so
the document is immediately invisible (404) while downstream stores still hold
data. This module is the worker the HLD promises: it drains the outbox,
deleting Qdrant vectors and residual Postgres rows per tombstoned document and
marking each row done.

Design notes:
- Multi-replica safe: pending rows are claimed with ``FOR UPDATE SKIP LOCKED``,
  so two replicas never process the same row twice (one gets it, the other
  skips past it).
- ``object_store`` rows: this repository never persists raw bytes (uploads are
  processed and discarded; ``no_retention`` additionally skips persistence), so
  raw-object deletion is delegated to the deployment's object-store lifecycle
  policy; the sweep marks those rows done and logs the delegation.
- Failures mark the row ``error`` and move on - one poisoned row must not
  block the rest of the queue. A later sweep pass retries ``error`` rows too
  (they are treated as pending).
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import logging
from collections.abc import Callable
from typing import Any

from db.models import ErasureOutbox, QaPair, Section
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

_logger = logging.getLogger(__name__)

VectorDelete = Callable[[str, str], None]
"""Signature of the vector-store delete callable: ``(doc_id, tenant_id)``."""

_BATCH_SIZE = 64
"""Maximum outbox rows claimed per sweep pass."""


def sweep_pending_outbox(
    session_factory: sessionmaker[Session],
    delete_vectors_for_doc: VectorDelete,
    *,
    object_store_mode: str = "none",
) -> int:
    """Process one batch of pending erasure-outbox rows.

    Args:
        session_factory: Synchronous sessionmaker bound to the structure store
            (the same database that holds ``erasure_outbox``).
        delete_vectors_for_doc: Callable ``(doc_id, tenant_id) -> None`` that
            removes the document's vectors from the vector store.
        object_store_mode: ``none`` when this service never persists raw bytes
            (object_store rows are delegated and marked done); ``external``
            when the deployment stores raw bytes externally - object_store rows
            are then left for the external worker and not claimed here, because
            marking them done would fake erasure compliance.

    Returns:
        The number of rows processed (done or marked error).

    Raises:
        Exception: Propagates only infrastructure failures of the claim query
            itself; per-row failures are recorded on the row instead.
    """
    from backend.app.api.interfaces import DependencyUnavailable

    processed = 0
    with session_factory() as session:
        try:
            claimable: list[Any] = [ErasureOutbox.status.in_(["pending", "error"])]
            if object_store_mode == "external":
                # Raw bytes live in an external store: those rows belong to the
                # external worker, so this sweep must not claim (or complete)
                # them.
                claimable.append(ErasureOutbox.store != "object_store")
            rows = (
                session.execute(
                    select(ErasureOutbox)
                    .where(*claimable)
                    .order_by(ErasureOutbox.outbox_id)
                    .limit(_BATCH_SIZE)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
        except Exception as exc:
            raise DependencyUnavailable(
                f"erasure sweep could not claim rows: {type(exc).__name__}"
            ) from exc
        if not rows:
            return 0

        for row in rows:
            try:
                if row.store == "qdrant":
                    delete_vectors_for_doc(row.doc_id, row.tenant_id)
                elif row.store == "postgres":
                    # Residual structure rows: sections and any qa_pairs that
                    # predate the synchronous tombstone purge. The documents row
                    # itself STAYS as the erasure record (tombstone).
                    session.execute(
                        delete(Section).where(
                            Section.doc_id == row.doc_id,
                            Section.tenant_id == row.tenant_id,
                        )
                    )
                    session.execute(
                        delete(QaPair).where(
                            QaPair.doc_id == row.doc_id,
                            QaPair.tenant_id == row.tenant_id,
                        )
                    )
                else:
                    # object_store: this repository never persists raw bytes;
                    # deletion is delegated to the deployment's object-store
                    # lifecycle policy (logged for auditability).
                    _logger.info(
                        "erasure outbox object_store row delegated to deployment "
                        "lifecycle policy doc_id=%s",
                        row.doc_id,
                    )
                row.status = "done"
                row.processed_at = _dt.datetime.now(_dt.UTC)
                processed += 1
            except Exception as exc:  # noqa: BLE001 - one bad row must not block the queue
                row.status = "error"
                row.processed_at = _dt.datetime.now(_dt.UTC)
                _logger.error(
                    "erasure sweep row failed doc_id=%s store=%s: %s",
                    row.doc_id,
                    row.store,
                    exc,
                )
        session.commit()
    return processed


async def run_sweeper_forever(
    session_factory: sessionmaker[Session],
    delete_vectors_for_doc: VectorDelete,
    interval_seconds: float,
    *,
    object_store_mode: str = "none",
) -> None:
    """Periodically drain the erasure outbox until the process stops.

    Args:
        session_factory: Synchronous sessionmaker for the structure store.
        delete_vectors_for_doc: Callable ``(doc_id, tenant_id) -> None``.
        interval_seconds: Seconds between passes; values <= 0 disable the loop.
        object_store_mode: Passed through to :func:`sweep_pending_outbox`.
    """
    if interval_seconds <= 0:
        return
    while True:
        try:
            await asyncio.to_thread(
                sweep_pending_outbox,
                session_factory,
                delete_vectors_for_doc,
                object_store_mode=object_store_mode,
            )
        except Exception:  # noqa: BLE001 - the sweeper must never crash the app
            _logger.warning("erasure sweep pass failed; retrying next interval", exc_info=True)
        await asyncio.sleep(interval_seconds)


def count_pending_outbox(session_factory: sessionmaker[Session]) -> int:
    """Return the number of outstanding (pending/error) outbox rows.

    Args:
        session_factory: Synchronous sessionmaker for the structure store.

    Returns:
        The outstanding row count (0 when the store is unreachable, logged).
    """
    from backend.app.api.interfaces import DependencyUnavailable

    stmt = select(ErasureOutbox.outbox_id).where(
        ErasureOutbox.status.in_(["pending", "error"])
    )
    try:
        with session_factory() as session:
            return len(session.execute(stmt).all())
    except Exception as exc:  # noqa: BLE001 - probe-style helper, never fatal
        _logger.warning("pending outbox count failed: %s", type(exc).__name__)
        raise DependencyUnavailable("erasure outbox unreachable") from exc
