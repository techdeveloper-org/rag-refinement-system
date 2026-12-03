"""OCR fallback for scanned/image-only PDFs (FR-017).

Three problems are solved here:

1. **Detection** — a PDF whose pages carry almost no extractable text is a scanned
   document. ``is_image_only()`` scores text density per page so the caller knows
   whether OCR is required *before* it produces an empty or near-empty index.
2. **Extraction** — a ``OcrProvider`` Protocol with two adapters:
   ``AzureDocumentIntelligenceOcr`` (the provider named by the product
   requirement) and ``TesseractOcr`` (local, via PyMuPDF's OCR bridge). Providers
   are selected by configuration; nothing is hardcoded.
3. **Honest failure** — when a document needs OCR and no provider is configured,
   ``OcrUnavailableError`` is raised so ingestion fails loudly (HTTP 422 with an
   actionable message) instead of silently indexing a text-less document that
   would route and answer from nothing.

The Azure adapter speaks the Document Intelligence REST API
(``POST {endpoint}/documentintelligence/documentModels/prebuilt-read:analyze`` →
poll ``Operation-Location``) and is fully testable with a mocked transport.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

_logger = logging.getLogger(__name__)

MIN_CHARS_PER_PAGE = 40
"""Below this average extractable characters per page, a PDF is treated as scanned."""

AZURE_API_VERSION = "2024-11-30"
"""Azure Document Intelligence API version used by the adapter."""


class OcrUnavailableError(RuntimeError):
    """Raised when OCR is required but no OCR provider is configured."""


@dataclass(frozen=True)
class OcrResult:
    """Extracted text for one page.

    Attributes:
        pages: One-based page number -> extracted text.
        provider: Provider name that produced the text (for observability).
    """

    pages: dict[int, str]
    provider: str


@runtime_checkable
class OcrProvider(Protocol):
    """OCR extraction interface (FR-017)."""

    name: str

    def extract(self, pdf_bytes: bytes) -> OcrResult:
        """Return per-page OCR text for the given PDF bytes."""
        ...


def text_density(texts: list[str]) -> float:
    """Return the average extractable characters per page.

    Args:
        texts: Per-page extracted text.

    Returns:
        Average non-whitespace character count per page (0.0 when no pages).
    """
    if not texts:
        return 0.0
    return sum(len("".join(text.split())) for text in texts) / len(texts)


def is_image_only(
    texts: list[str],
    min_chars_per_page: int = MIN_CHARS_PER_PAGE,
    image_counts: list[int] | None = None,
) -> bool:
    """Decide whether a document is a scanned/image-only PDF.

    A document counts as scanned when it carries too little extractable text
    **and** its pages actually embed raster images. The image check matters: a
    text PDF or an empty fixture has no images and must not be sent to OCR just
    because its text is sparse.

    Args:
        texts: Per-page extracted text.
        min_chars_per_page: Density threshold below which the document is scanned.
        image_counts: Per-page embedded-image counts (``Page.image_count``).

    Returns:
        True when the document needs OCR to become indexable.
    """
    if not texts:
        return False
    if image_counts is not None and sum(image_counts) == 0:
        return False
    return text_density(texts) < min_chars_per_page


class TesseractOcr:
    """Local OCR via PyMuPDF's Tesseract bridge (no cloud dependency).

    Requires the Tesseract binary to be installed; if it is missing, extraction
    raises :class:`OcrUnavailableError` with installation guidance.
    """

    name = "tesseract"

    _WINDOWS_TESSDATA_CANDIDATES = (
        r"C:\Program Files\Tesseract-OCR\tessdata",
        r"C:\Program Files (x86)\Tesseract-OCR\tessdata",
    )

    def __init__(self, language: str = "eng", dpi: int = 300) -> None:
        """Initialize the adapter.

        Args:
            language: Tesseract language pack (``eng``, ``deu``, ``hin``...).
            dpi: Rasterisation resolution; 300 is the accuracy/latency sweet spot.
        """
        self._language = language
        self._dpi = dpi
        self._ensure_tessdata()

    @classmethod
    def _ensure_tessdata(cls) -> None:
        """Point PyMuPDF at a Tesseract language pack when the env omits one.

        PyMuPDF's OCR bridge resolves ``TESSDATA_PREFIX`` from the process
        environment and otherwise probes for an installed Tesseract; the probe is
        unreliable across shells on Windows (a fresh process without the variable
        fails intermittently even though Tesseract is installed). Exporting the
        variable from inside the adapter makes OCR deterministic for every caller
        instead of depending on the invoking shell's environment.
        """
        import os

        if os.environ.get("TESSDATA_PREFIX"):
            return
        for candidate in cls._WINDOWS_TESSDATA_CANDIDATES:
            if os.path.isdir(candidate):
                os.environ["TESSDATA_PREFIX"] = candidate
                return

    def extract(self, pdf_bytes: bytes) -> OcrResult:
        """OCR every page locally with Tesseract.

        Args:
            pdf_bytes: The PDF content.

        Returns:
            The per-page OCR text.

        Raises:
            OcrUnavailableError: When Tesseract is not installed or fails.
        """
        try:
            import fitz  # PyMuPDF
        except ImportError as exc:  # pragma: no cover - PyMuPDF is a runtime dep
            raise OcrUnavailableError("PyMuPDF is required for OCR") from exc

        pages: dict[int, str] = {}
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            zoom = self._dpi / 72.0
            matrix = fitz.Matrix(zoom, zoom)
            for index in range(document.page_count):
                page = document.load_page(index)
                pixmap = page.get_pixmap(matrix=matrix)
                try:
                    textpage = pixmap.pdfocr_tobytes(language=self._language)
                except Exception as exc:  # noqa: BLE001 - PyMuPDF raises RuntimeError variants
                    # Log the real cause before normalising: swallowing it made a
                    # transient Tesseract failure indistinguishable from a missing
                    # install, which sent debugging down the wrong path.
                    _logger.warning(
                        "tesseract OCR page extraction failed: %s: %s",
                        type(exc).__name__,
                        exc,
                    )
                    textpage = None
                if textpage is None:
                    raise OcrUnavailableError(
                        "Tesseract is not available. Install it "
                        "(https://tesseract-ocr.github.io/) or configure "
                        "AZURE_DOC_INTELLIGENCE_ENDPOINT/KEY."
                    )
                ocr_document = fitz.open(stream=textpage, filetype="pdf")
                try:
                    pages[index + 1] = ocr_document.load_page(0).get_text("text")
                finally:
                    ocr_document.close()
        finally:
            document.close()
        return OcrResult(pages=pages, provider=self.name)


class AzureDocumentIntelligenceOcr:
    """Azure AI Document Intelligence ``prebuilt-read`` adapter (FR-017).

    Submits an analyze request, polls the operation, and concatenates the returned
    per-page lines. All endpoints/keys come from configuration (12-factor); HTTP is
    injected so the adapter is testable without network access.
    """

    name = "azure-document-intelligence"

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        *,
        client: Any | None = None,
        api_version: str = AZURE_API_VERSION,
        poll_interval: float = 1.0,
        timeout_seconds: float = 120.0,
    ) -> None:
        """Initialize the adapter.

        Args:
            endpoint: Resource endpoint, e.g. ``https://x.cognitiveservices.azure.com``.
            api_key: Subscription key (never logged).
            client: Optional ``httpx.Client`` for tests.
            api_version: Document Intelligence API version.
            poll_interval: Seconds between operation polls.
            timeout_seconds: Overall budget for analyze + polling.
        """
        self._endpoint = endpoint.rstrip("/")
        self._api_key = api_key
        self._client = client
        self._api_version = api_version
        self._poll = poll_interval
        self._timeout = timeout_seconds

    def _http(self) -> Any:
        """Return the HTTP client, constructing one lazily.

        Returns:
            An ``httpx.Client``.
        """
        if self._client is None:
            import httpx

            self._client = httpx.Client(timeout=30.0)
        return self._client

    def extract(self, pdf_bytes: bytes) -> OcrResult:
        """Run the analyze operation and return per-page text.

        Args:
            pdf_bytes: The PDF content.

        Returns:
            The per-page OCR text.

        Raises:
            OcrUnavailableError: On any transport/API failure or timeout.
        """
        url = (
            f"{self._endpoint}/documentintelligence/documentModels/"
            f"prebuilt-read:analyze?api-version={self._api_version}"
        )
        headers = {
            "Ocp-Apim-Subscription-Key": self._api_key,
            "Content-Type": "application/pdf",
        }
        client = self._http()
        try:
            response = client.post(url, headers=headers, content=pdf_bytes)
            if response.status_code not in (200, 202):
                raise OcrUnavailableError(
                    f"Azure Document Intelligence rejected the request "
                    f"(HTTP {response.status_code})."
                )
            operation_url = response.headers.get("operation-location") or response.headers.get(
                "Operation-Location"
            )
            if not operation_url:
                raise OcrUnavailableError(
                    "Azure Document Intelligence returned no operation-location header."
                )
            deadline = time.monotonic() + self._timeout
            while time.monotonic() < deadline:
                poll = client.get(
                    operation_url,
                    headers={"Ocp-Apim-Subscription-Key": self._api_key},
                )
                payload = poll.json()
                status = str(payload.get("status", "")).lower()
                if status == "succeeded":
                    return self._to_result(payload)
                if status == "failed":
                    raise OcrUnavailableError("Azure Document Intelligence analysis failed.")
                time.sleep(self._poll)
        except OcrUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalised to the feature's error type
            raise OcrUnavailableError(
                f"Azure Document Intelligence unavailable: {type(exc).__name__}"
            ) from exc
        raise OcrUnavailableError("Azure Document Intelligence timed out.")

    def _to_result(self, payload: dict[str, Any]) -> OcrResult:
        """Convert an analyze result payload into per-page text.

        Args:
            payload: The analyze response body.

        Returns:
            The per-page OCR text.
        """
        pages: dict[int, str] = {}
        analyze = payload.get("analyzeResult") or {}
        for page in analyze.get("pages") or []:
            number = int(page.get("pageNumber", len(pages) + 1))
            lines = [str(line.get("content", "")) for line in page.get("lines") or []]
            pages[number] = "\n".join(line for line in lines if line)
        if not pages:
            content = str(analyze.get("content", ""))
            if content:
                pages[1] = content
        return OcrResult(pages=pages, provider=self.name)


def build_ocr_provider(
    *,
    azure_endpoint: str | None = None,
    azure_key: str | None = None,
    prefer_tesseract: bool = False,
) -> OcrProvider | None:
    """Select the configured OCR provider, if any.

    Args:
        azure_endpoint: Azure DI endpoint (``AZURE_DOC_INTELLIGENCE_ENDPOINT``).
        azure_key: Azure DI key (``AZURE_DOC_INTELLIGENCE_KEY``).
        prefer_tesseract: Prefer the local Tesseract provider when available.

    Returns:
        A provider, or None when OCR is not configured.
    """
    if prefer_tesseract:
        return TesseractOcr()
    if azure_endpoint and azure_key:
        return AzureDocumentIntelligenceOcr(azure_endpoint, azure_key)
    return None


def apply_ocr(
    pdf_bytes: bytes,
    page_texts: list[str],
    provider: OcrProvider | None,
    *,
    force: bool = False,
    image_counts: list[int] | None = None,
) -> OcrResult | None:
    """Run OCR when the document needs it (or when forced by the caller).

    Args:
        pdf_bytes: Raw PDF bytes.
        page_texts: Text already extracted by the parser.
        provider: The configured OCR provider (None when unconfigured).
        force: Run OCR even when the document has extractable text.
        image_counts: Per-page embedded-image counts used by the detection rule.

    Returns:
        The OCR result, or None when the document needs no OCR.

    Raises:
        OcrUnavailableError: When OCR is needed but no provider is configured.
    """
    needed = force or is_image_only(page_texts, image_counts=image_counts)
    if not needed:
        return None
    if provider is None:
        raise OcrUnavailableError(
            "This PDF appears to be scanned (little or no extractable text) and no "
            "OCR provider is configured. Set AZURE_DOC_INTELLIGENCE_ENDPOINT and "
            "AZURE_DOC_INTELLIGENCE_KEY, or install Tesseract for local OCR."
        )
    _logger.info("running OCR fallback via provider=%s", provider.name)
    return provider.extract(pdf_bytes)
