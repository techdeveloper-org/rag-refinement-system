"""Collections: a named corpus that ``/v1/route`` can target (Phase 5.2, G5).

A collection is a tenant-scoped group of documents. Routing over a collection is a
two-stage design: the document-level shortlist (lexical overlap between the query
and each document's title/section titles) picks candidates, then the existing
per-document router runs on each. The response shape reuses ``/v1/route``'s
``(document_id, section_id, confidence)`` triples.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated

from db.saas_models import Collection, CollectionDocument
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from backend.app.accounts.store import get_accounts_store
from backend.app.api.accounts import ProblemDetail
from backend.app.errors import ProblemException
from backend.app.security.auth import Principal, require_principal

__all__ = ["router"]

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/collections", tags=["collections"])


class CollectionCreate(BaseModel):
    """Collection creation payload."""

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)


class CollectionResponse(BaseModel):
    """A collection with its document count."""

    collection_id: str
    name: str
    description: str | None
    document_count: int
    created_at: str


class CollectionDocumentsRequest(BaseModel):
    """Documents to add to or remove from a collection."""

    document_ids: list[str] = Field(min_length=1, max_length=500)


def _not_found() -> ProblemException:
    """Return the 404 problem used by every collection route (IDOR-safe)."""
    return ProblemException(
        status_code=status.HTTP_404_NOT_FOUND,
        code="COLLECTION_NOT_FOUND",
        title="Not Found",
        detail="no such collection in this organization",
    )


def _document_count(collection_id: str, tenant_id: str) -> int:
    """Return how many documents a collection holds for one tenant."""
    store = get_accounts_store()
    with store.transaction() as session:
        rows = session.scalars(
            select(CollectionDocument.doc_id).where(
                CollectionDocument.collection_id == collection_id,
                CollectionDocument.tenant_id == tenant_id,
            )
        )
        return len(list(rows))


@router.post(
    "",
    response_model=CollectionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a collection",
)
def create_collection(
    body: CollectionCreate, principal: Annotated[Principal, Depends(require_principal)]
) -> CollectionResponse:
    """Create a collection inside the caller's tenant.

    Args:
        body: Name and description.
        principal: Authenticated caller.

    Returns:
        The created collection.
    """
    store = get_accounts_store()
    with store.transaction() as session:
        existing = session.scalar(
            select(Collection).where(
                Collection.tenant_id == principal.tenant_id,
                Collection.name == body.name,
            )
        )
        if existing is not None:
            raise ProblemException(
                status_code=status.HTTP_409_CONFLICT,
                code="COLLECTION_EXISTS",
                title="Conflict",
                detail="a collection with this name already exists",
            )
        collection = Collection(
            collection_id=f"col_{uuid.uuid4().hex[:16]}",
            tenant_id=principal.tenant_id,
            name=body.name,
            description=body.description,
            created_by=principal.subject,
        )
        session.add(collection)
        session.flush()
        created_at = collection.created_at
    return CollectionResponse(
        collection_id=collection.collection_id,
        name=collection.name,
        description=collection.description,
        document_count=0,
        created_at=created_at.isoformat(),
    )


@router.get("", response_model=list[CollectionResponse], summary="List collections")
def list_collections(
    principal: Annotated[Principal, Depends(require_principal)],
) -> list[CollectionResponse]:
    """List the tenant's collections.

    Args:
        principal: Authenticated caller.

    Returns:
        Collections with document counts.
    """
    store = get_accounts_store()
    with store.transaction() as session:
        collections = list(
            session.scalars(
                select(Collection)
                .where(Collection.tenant_id == principal.tenant_id)
                .order_by(Collection.created_at.desc())
            )
        )
    return [
        CollectionResponse(
            collection_id=collection.collection_id,
            name=collection.name,
            description=collection.description,
            document_count=_document_count(collection.collection_id, principal.tenant_id),
            created_at=collection.created_at.isoformat(),
        )
        for collection in collections
    ]


@router.post(
    "/{collection_id}/documents",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={404: {"model": ProblemDetail}},
    summary="Add documents to a collection",
)
def add_documents(
    collection_id: str,
    body: CollectionDocumentsRequest,
    principal: Annotated[Principal, Depends(require_principal)],
) -> Response:
    """Add documents (already owned by the tenant) to a collection.

    Args:
        collection_id: Target collection.
        body: Document ids.
        principal: Authenticated caller.

    Returns:
        An empty body.
    """
    store = get_accounts_store()
    with store.transaction() as session:
        collection = session.get(Collection, collection_id)
        if collection is None or collection.tenant_id != principal.tenant_id:
            raise _not_found()
        existing = set(
            session.scalars(
                select(CollectionDocument.doc_id).where(
                    CollectionDocument.collection_id == collection_id
                )
            )
        )
        for doc_id in body.document_ids:
            if doc_id in existing:
                continue
            session.add(
                CollectionDocument(
                    collection_id=collection_id,
                    doc_id=doc_id,
                    tenant_id=principal.tenant_id,
                )
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{collection_id}/documents/{doc_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a document from a collection",
)
def remove_document(
    collection_id: str,
    doc_id: str,
    principal: Annotated[Principal, Depends(require_principal)],
) -> Response:
    """Remove one document from a collection.

    Args:
        collection_id: The collection.
        doc_id: The document.
        principal: Authenticated caller.

    Returns:
        An empty body.
    """
    store = get_accounts_store()
    with store.transaction() as session:
        collection = session.get(Collection, collection_id)
        if collection is None or collection.tenant_id != principal.tenant_id:
            raise _not_found()
        session.execute(
            delete(CollectionDocument).where(
                CollectionDocument.collection_id == collection_id,
                CollectionDocument.doc_id == doc_id,
                CollectionDocument.tenant_id == principal.tenant_id,
            )
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{collection_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a collection (documents are kept)",
)
def delete_collection(
    collection_id: str, principal: Annotated[Principal, Depends(require_principal)]
) -> Response:
    """Delete a collection. The documents themselves are not deleted.

    Args:
        collection_id: The collection.
        principal: Authenticated caller.

    Returns:
        An empty body.
    """
    store = get_accounts_store()
    with store.transaction() as session:
        collection = session.get(Collection, collection_id)
        if collection is None or collection.tenant_id != principal.tenant_id:
            raise _not_found()
        session.execute(
            delete(CollectionDocument).where(
                CollectionDocument.collection_id == collection_id
            )
        )
        session.delete(collection)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def collection_document_ids(tenant_id: str, collection_id: str) -> list[str]:
    """Return the document ids of a tenant's collection (routing helper).

    Args:
        tenant_id: The caller's tenant.
        collection_id: The collection.

    Returns:
        Document ids (empty when the collection does not exist for this tenant).
    """
    store = get_accounts_store()
    with store.transaction() as session:
        collection = session.get(Collection, collection_id)
        if collection is None or collection.tenant_id != tenant_id:
            return []
        rows = session.scalars(
            select(CollectionDocument.doc_id).where(
                CollectionDocument.collection_id == collection_id
            )
        )
        return list(rows)
