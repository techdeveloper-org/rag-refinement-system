"""Thin, typed Python client for the RAG Refinement Routing API.

Design goals (mission 5.4): no dependencies beyond ``httpx``, retries with jitter on
transient failures, an explicit typed error for a RFC 7807 problem, and a
``routed_scope()`` helper that drops straight into a retriever.

    from rag_refinement import RagRefinementClient

    client = RagRefinementClient(api_key="rk_live_...")
    result = client.route("doc_123", "What is the refund window?")
    for section in result.relevant_sections:
        print(section.title, section.page_start, section.page_end)

Drop-in with LangChain:

    docs = loader.load()
    scope = client.route(doc_id, question).page_ranges
    context = [page for page in docs if page.metadata["page"] in scope]

Package metadata lives in ``pyproject.toml``; publishing to PyPI is a HANDOFF item.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx

__all__ = [
    "ApiError",
    "RagRefinementClient",
    "RouteResult",
    "RelevantSection",
    "Document",
    "create_async_client",
]

__version__ = "0.1.0"

_RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


class ApiError(RuntimeError):
    """An RFC 7807 problem returned by the API.

    Attributes:
        status: HTTP status code.
        code: Machine-readable problem code (``QUOTA_EXCEEDED``, ...).
        detail: Human-readable explanation.
        problem: The full problem document (extension members included).
    """

    def __init__(self, status: int, problem: dict[str, Any]) -> None:
        self.status = status
        self.code = str(problem.get("code", "UNKNOWN"))
        self.detail = str(problem.get("detail", problem.get("title", "request failed")))
        self.problem = problem
        hint = ""
        if self.code == "QUOTA_EXCEEDED":
            hint = (
                f" (plan={problem.get('plan')} used={problem.get('used')}"
                f"/{problem.get('limit')}, upgrade: {problem.get('upgrade_url')})"
            )
        elif self.code == "RATE_LIMITED":
            hint = " (retry after backoff)"
        super().__init__(f"{self.status} {self.code}: {self.detail}{hint}")


@dataclass(frozen=True)
class RelevantSection:
    """A routed section with its page range and confidence."""

    section_id: str
    title: str | None
    page_start: int | None
    page_end: int | None
    confidence: float
    document_id: str | None = None


@dataclass(frozen=True)
class RouteResult:
    """The routing decision.

    Attributes:
        relevant_sections: Routed sections in ranked order.
        page_ranges: ``[(start, end), ...]`` parallel to the sections.
        confidence: Per-section confidence.
        fallback: True when routing abstained (use full-document retrieval).
        rationale: Why these sections were chosen.
        query_id: Correlation id to quote in a support request.
        token_reduction_estimate: Server-side estimate (display only).
    """

    relevant_sections: tuple[RelevantSection, ...]
    page_ranges: tuple[tuple[int, int], ...]
    confidence: tuple[float, ...]
    fallback: bool
    rationale: str
    query_id: str | None = None
    token_reduction_estimate: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def routed_scope(self) -> list[str]:
        """Return the routed section ids - the filter to pass to your vector store."""
        return [section.section_id for section in self.relevant_sections]

    def page_numbers(self) -> set[int]:
        """Return every page covered by the routed sections."""
        pages: set[int] = set()
        for start, end in self.page_ranges:
            pages.update(range(start, end + 1))
        return pages


@dataclass(frozen=True)
class Document:
    """A document as reported by the API."""

    doc_id: str
    title: str | None
    total_pages: int


class RagRefinementClient:
    """Synchronous client.

    Args:
        api_key: An ``rk_live_...`` API key. Never hardcode it: read it from the
            environment.
        base_url: API root.
        timeout: Per-request timeout in seconds.
        max_retries: Retries for transient failures (jittered exponential backoff).
        transport: Optional httpx transport (tests).
    """

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.rag-refinement.example.com",
        timeout: float = 30.0,
        max_retries: int = 3,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("api_key is required")
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers={
                "X-API-Key": api_key,
                "User-Agent": f"rag-refinement-python/{__version__}",
            },
            transport=transport,
        )
        self._max_retries = max_retries

    # -------------------------------------------------------------- internals
    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Issue one request, retrying transient failures.

        Args:
            method: HTTP method.
            path: Request path.
            json_body: Optional JSON payload.
            idempotency_key: Optional ``Idempotency-Key`` header so a retry is safe.

        Returns:
            The parsed JSON body.

        Raises:
            ApiError: On a 4xx/5xx problem document.
        """
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        last_error: Exception | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = self._client.request(method, path, json=json_body, headers=headers)
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt == self._max_retries:
                    raise ApiError(0, {"code": "NETWORK_ERROR", "detail": str(exc)}) from exc
                time.sleep(min(8.0, 0.4 * 2**attempt) + random.random() * 0.2)  # noqa: S311
                continue
            if response.status_code in _RETRY_STATUS and attempt < self._max_retries:
                retry_after = response.headers.get("Retry-After")
                delay = float(retry_after) if retry_after else min(8.0, 0.4 * 2**attempt)
                time.sleep(delay + random.random() * 0.2)  # noqa: S311
                continue
            if response.status_code >= 400:
                try:
                    problem = response.json()
                except json.JSONDecodeError:
                    problem = {"code": "HTTP_ERROR", "detail": response.text[:200]}
                raise ApiError(response.status_code, problem)
            if response.status_code == 204 or not response.content:
                return {}
            return dict(response.json())
        raise ApiError(0, {"code": "NETWORK_ERROR", "detail": str(last_error)})

    # ------------------------------------------------------------------- API
    def health(self) -> dict[str, Any]:
        """Return the service health payload."""
        return self._request("GET", "/health")

    def route(
        self,
        document_id: str | None = None,
        query: str = "",
        *,
        document_ids: list[str] | None = None,
        collection_id: str | None = None,
        confidence_threshold: float = 0.7,
        max_sections: int = 3,
        rerank: bool = False,
        idempotency_key: str | None = None,
    ) -> RouteResult:
        """Route a query to document sections.

        Args:
            document_id: Single document to route over.
            query: The user question.
            document_ids: Route over several documents at once.
            collection_id: Route over a named corpus.
            confidence_threshold: Inclusion threshold.
            max_sections: Maximum sections returned.
            rerank: Ask the server to reorder by retrieval evidence.
            idempotency_key: Optional idempotency key.

        Returns:
            A :class:`RouteResult`.

        Raises:
            ValueError: When no selector is given.
            ApiError: On a problem response.
        """
        body: dict[str, Any] = {
            "query": query,
            "confidence_threshold": confidence_threshold,
            "max_sections": max_sections,
            "rerank": rerank,
        }
        if collection_id:
            body["collection_id"] = collection_id
        elif document_ids:
            body["document_ids"] = document_ids
        elif document_id:
            body["document_id"] = document_id
        else:
            raise ValueError(
                "one of document_id, document_ids or collection_id is required"
            )
        payload = self._request(
            "POST", "/v1/route", json_body=body, idempotency_key=idempotency_key
        )
        sections = tuple(
            RelevantSection(
                section_id=str(section.get("section_id", "")),
                title=section.get("title"),
                page_start=section.get("page_start"),
                page_end=section.get("page_end"),
                confidence=float(section.get("confidence", 0.0)),
                document_id=section.get("document_id"),
            )
            for section in payload.get("relevant_sections_detail")
            or [
                {
                    **section,
                    "confidence": (payload.get("confidence") or [0.0])[index]
                    if index < len(payload.get("confidence") or [])
                    else 0.0,
                }
                for index, section in enumerate(payload.get("relevant_sections") or [])
                if isinstance(section, dict)
            ]
        )
        return RouteResult(
            relevant_sections=sections,
            page_ranges=tuple(
                (int(pair[0]), int(pair[1])) for pair in payload.get("page_ranges") or []
            ),
            confidence=tuple(float(value) for value in payload.get("confidence") or []),
            fallback=bool(payload.get("fallback")),
            rationale=str(payload.get("rationale", "")),
            query_id=payload.get("query_id"),
            token_reduction_estimate=payload.get("token_reduction_estimate"),
            raw=payload,
        )

    def iter_route(
        self, questions: list[str], document_id: str, **kwargs: Any
    ) -> Iterator[tuple[str, RouteResult]]:
        """Route many questions over one document.

        Args:
            questions: The questions.
            document_id: The document.
            **kwargs: Passed to :meth:`route`.

        Yields:
            ``(question, result)`` pairs.
        """
        for question in questions:
            yield question, self.route(document_id, question, **kwargs)

    def upload_document(
        self, path: str, *, filename: str | None = None
    ) -> Document:
        """Upload a PDF/DOCX and return the ingested document.

        Args:
            path: Local file path.
            filename: Override the filename sent to the API.

        Returns:
            The ingested :class:`Document`.
        """
        with open(path, "rb") as handle:  # noqa: PTH123
            files = {"file": (filename or path.split("/")[-1], handle.read(), "application/pdf")}
        response = self._client.post("/v1/documents", files=files)
        if response.status_code >= 400:
            raise ApiError(response.status_code, dict(response.json()))
        payload = dict(response.json())
        return Document(
            doc_id=str(payload.get("doc_id", "")),
            title=payload.get("title"),
            total_pages=int(payload.get("total_pages", 0)),
        )

    def usage(self) -> dict[str, Any]:
        """Return usage for the current period (requires a JWT, not an API key)."""
        return self._request("GET", "/v1/usage")

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def __enter__(self) -> RagRefinementClient:
        """Enter a context manager."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close the client on exit."""
        self.close()


def create_async_client(
    api_key: str,
    *,
    base_url: str = "https://api.rag-refinement.example.com",
    timeout: float = 30.0,
) -> httpx.AsyncClient:
    """Return a pre-configured ``httpx.AsyncClient`` for asyncio users.

    A thin factory rather than a second client class: the request shape is identical
    and duplicating it would only double the surface to keep in sync.

    Args:
        api_key: An ``rk_live_...`` key.
        base_url: API root.
        timeout: Per-request timeout.

    Returns:
        An ``AsyncClient`` with the auth header set.
    """
    return httpx.AsyncClient(
        base_url=base_url.rstrip("/"),
        timeout=timeout,
        headers={
            "X-API-Key": api_key,
            "User-Agent": f"rag-refinement-python/{__version__}",
        },
    )
