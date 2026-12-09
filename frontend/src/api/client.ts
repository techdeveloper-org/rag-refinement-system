import { toApiError } from "@/api/errors";
import type { CredentialKind, SessionCredential } from "@/config";
import type {
  DataAccessExport,
  Document,
  DocumentId,
  DocumentListResponse,
  IngestRequestFields,
  IngestResponse,
  QaDatasetResponse,
  QuizHistoryResponse,
  QuizResultResponse,
  QuizStartResponse,
  IngestProgressEvent,
  ResidencyRegion,
  RouteRequest,
  RouteResponse,
  TocResponse,
} from "@/api/types";

/** Resolves a JWT bearer token for the current personal-tool session. */
export type TokenProvider = () => string | null;

/** Resolves the active session credential (JWT bearer or enterprise API key). */
export type CredentialProvider = () => SessionCredential | null;
/** Configuration for the typed API client. */
export interface ApiClientConfig {
  baseUrl: string;
  getToken?: TokenProvider;
  getCredential?: CredentialProvider;
  fetchImpl?: typeof fetch;
}

/** Optional page-based pagination + domain filter for document listing. */
export interface ListDocumentsParams {
  page?: number;
  pageSize?: number;
  domain?: string;
}

const JSON_CONTENT_TYPE = "application/json";

/**
 * Typed HTTP client for the RAG Refinement System personal-tool surface.
 *
 * Wraps `fetch` with JWT bearer auth, JSON (de)serialization, and RFC 7807
 * error translation. The streaming `POST /v1/answer` endpoint is consumed by a
 * dedicated SSE client (see `sse.ts`) and is intentionally not modelled here.
 */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly getToken?: TokenProvider;
  private readonly getCredential?: CredentialProvider;
  private readonly fetchImpl: typeof fetch;

  public constructor(config: ApiClientConfig) {
    this.baseUrl = config.baseUrl.replace(/\/+$/u, "");
    this.getToken = config.getToken;
    this.getCredential = config.getCredential;
    this.fetchImpl = config.fetchImpl ?? globalThis.fetch.bind(globalThis);
  }

  /** Build the auth headers, omitting them when no credential is available. */
  private authHeader(): Record<string, string> {
    const credential =
      this.getCredential !== undefined
        ? this.getCredential()
        : this.getToken === undefined
          ? null
          : (() => {
              const token = this.getToken();
              return token === null ? null : { kind: "jwt" as const, value: token };
            })();
    if (credential === null) {
      return {};
    }
    return credential.kind === "api_key"
      ? { "X-API-Key": credential.value }
      : { Authorization: `Bearer ${credential.value}` };
  }

  /**
   * Issue a JSON request and decode the response, raising an ApiError on any
   * non-2xx status.
   *
   * @param path - Path relative to the configured base URL.
   * @param init - Fetch init overrides (method, body, headers).
   * @returns The decoded JSON body typed as `T`.
   * @throws {ApiError} When the response status is not 2xx or decoding fails.
   */
  private async requestJson<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
      ...init,
      headers: {
        Accept: JSON_CONTENT_TYPE,
        ...this.authHeader(),
        ...(init.headers ?? {}),
      },
    });

    if (!response.ok) {
      const body = await this.safeParseJson(response);
      throw toApiError(response.status, body);
    }

    return (await response.json()) as T;
  }

  /** Parse a response body as JSON, returning null when the body is not JSON. */
  private async safeParseJson(response: Response): Promise<unknown> {
    try {
      return (await response.json()) as unknown;
    } catch {
      return null;
    }
  }

  /**
   * Verify a credential against the live API before establishing a session
   * (sign-in probe). Issues an authenticated `GET /v1/documents` with the
   * candidate credential and raises on any non-2xx response.
   *
   * @param kind - Whether the credential is a JWT bearer token or an API key.
   * @param value - The raw credential value.
   * @throws {ApiError} When the API rejects the credential.
   */
  public async verifyCredential(kind: CredentialKind, value: string): Promise<void> {
    const headers: Record<string, string> =
      kind === "api_key"
        ? { "X-API-Key": value }
        : { Authorization: `Bearer ${value}` };
    const response = await this.fetchImpl(
      `${this.baseUrl}/v1/documents?page_size=1`,
      { headers: { Accept: JSON_CONTENT_TYPE, ...headers } },
    );
    if (!response.ok) {
      const body = await this.safeParseJson(response);
      throw toApiError(response.status, body);
    }
  }

  /**
   * Upload and ingest a document (`POST /v1/documents`).
   *
   * @param file - The file to ingest (PDF or Word; the server sniffs the bytes).
   * @param fields - Optional ingestion fields (title, domain, no_retention, residency_region, ocr).
   * @returns The IngestResponse (201 first-time, 200 idempotent dedup).
   * @throws {ApiError} On 4xx/5xx (413/415 on bad uploads).
   */
  public async ingestDocument(
    file: File,
    fields: IngestRequestFields = {},
  ): Promise<IngestResponse> {
    const form = new FormData();
    form.append("file", file);
    if (fields.title !== undefined) {
      form.append("title", fields.title);
    }
    if (fields.domain !== undefined) {
      form.append("domain", fields.domain);
    }
    if (fields.no_retention !== undefined) {
      form.append("no_retention", String(fields.no_retention));
    }
    if (fields.residency_region !== undefined) {
      form.append("residency_region", fields.residency_region);
    }
    if (fields.ocr !== undefined) {
      form.append("ocr", String(fields.ocr));
    }
    if (fields.pdf_password !== undefined) {
      form.append("pdf_password", fields.pdf_password);
    }
    return this.requestJson<IngestResponse>("/v1/documents", {
      method: "POST",
      body: form,
    });
  }

  /**
   * Upload and ingest a document while streaming pipeline progress
   * (`POST /v1/documents/ingest-stream`, SSE).
   *
   * Emits one callback per pipeline stage (parse/toc/sections/embedding/
   * indexing/qa_dataset) and resolves with the final ingest result. In-band
   * error events (the stream has already started) surface as {@link ApiError}.
   *
   * @param file - The file to ingest (PDF or Word; the server sniffs the bytes).
   * @param fields - Optional ingestion fields (same as ingestDocument).
   * @param onProgress - Called with each progress event `{step, ...detail}`.
   * @returns The IngestResponse carried by the final event.
   * @throws {ApiError} On transport failure or an in-band error event.
   */
  public async ingestDocumentStream(
    file: File,
    fields: IngestRequestFields = {},
    onProgress: (event: IngestProgressEvent) => void,
  ): Promise<IngestResponse> {
    const form = new FormData();
    form.append("file", file);
    if (fields.title !== undefined) {
      form.append("title", fields.title);
    }
    if (fields.domain !== undefined) {
      form.append("domain", fields.domain);
    }
    if (fields.no_retention !== undefined) {
      form.append("no_retention", String(fields.no_retention));
    }
    if (fields.residency_region !== undefined) {
      form.append("residency_region", fields.residency_region);
    }
    if (fields.ocr !== undefined) {
      form.append("ocr", String(fields.ocr));
    }
    if (fields.pdf_password !== undefined) {
      form.append("pdf_password", fields.pdf_password);
    }
    const credential = this.getCredential !== undefined ? this.getCredential() : null;
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (credential !== null) {
      if (credential.kind === "api_key") {
        headers["X-API-Key"] = credential.value;
      } else {
        headers["Authorization"] = `Bearer ${credential.value}`;
      }
    }
    const response = await this.fetchImpl(
      `${this.baseUrl}/v1/documents/ingest-stream`,
      {
        method: "POST",
        headers,
        body: form,
      },
    );
    if (!response.ok || response.body === null) {
      const body = await this.safeParseJson(response);
      throw toApiError(response.status, body);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalEvent: IngestResponse | null = null;
    let errorEvent: { code: string; title?: string; detail?: string } | null = null;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        boundary = buffer.indexOf("\n\n");
        const eventName = /^event: (.+)$/m.exec(frame)?.[1] ?? "message";
        const dataLine = /^data: (.+)$/m.exec(frame)?.[1];
        if (dataLine === undefined) {
          continue;
        }
        const payload = JSON.parse(dataLine) as Record<string, unknown>;
        if (eventName === "progress") {
          onProgress(payload as unknown as IngestProgressEvent);
        } else if (eventName === "final") {
          finalEvent = payload.outcome as unknown as IngestResponse;
        } else if (eventName === "error") {
          errorEvent = {
            code: String(payload.code ?? "INGEST_FAILED"),
            title: payload.title === undefined ? undefined : String(payload.title),
            detail: payload.detail === undefined ? undefined : String(payload.detail),
          };
        }
      }
    }
    if (errorEvent !== null) {
      // In-band errors have HTTP 200 already on the wire, so re-raise as a
      // full RFC 7807 problem (isProblem requires type/title/status/code) at
      // the status the backend would have returned for this failure.
      throw toApiError(422, {
        type: `https://api.rag-refinement.example.com/problems/${errorEvent.code.toLowerCase()}`,
        title: errorEvent.title ?? errorEvent.code,
        status: 422,
        code: errorEvent.code,
        detail: errorEvent.detail,
      });
    }
    if (finalEvent === null) {
      throw toApiError(502, {
        code: "INGEST_STREAM_TRUNCATED",
        title: "Ingestion stream ended early",
      });
    }
    return finalEvent;
  }

  /**
   * Start a quiz session over a document's MCQ dataset
   * (`POST /v1/documents/{id}/quiz`).
   *
   * The correct answers never travel with the start payload; grading happens
   * server-side on submit.
   *
   * @param docId - The document to quiz on.
   * @param count - How many questions to sample (1..20).
   * @returns The session id and the sampled questions.
   * @throws {ApiError} 404 when the document has no MCQ pairs yet.
   */
  public async startQuiz(docId: DocumentId, count: number = 10): Promise<QuizStartResponse> {
    return this.requestJson<QuizStartResponse>(
      `/v1/documents/${encodeURIComponent(docId)}/quiz?count=${count}`,
      { method: "POST" },
    );
  }

  /**
   * Submit a quiz session for server-side grading
   * (`POST /v1/documents/{id}/quiz/{sessionId}/submit`).
   *
   * @param docId - The quizzed document.
   * @param sessionId - The session from startQuiz.
   * @param answers - The chosen option index per question id.
   * @returns Score, per-question outcomes and section citations.
   * @throws {ApiError} 404 for an unknown/expired session; 409 when already
   *   graded.
   */
  public async submitQuiz(
    docId: DocumentId,
    sessionId: string,
    answers: ReadonlyArray<{ question_id: string; choice: number }>,
  ): Promise<QuizResultResponse> {
    return this.requestJson<QuizResultResponse>(
      `/v1/documents/${encodeURIComponent(docId)}/quiz/${encodeURIComponent(sessionId)}/submit`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answers }),
      },
    );
  }

  /**
   * List a document's graded quiz attempts, newest first
   * (`GET /v1/documents/{id}/quiz/history`).
   *
   * @param docId - The quizzed document.
   * @param limit - Page size ceiling (1..50).
   * @returns The attempts and the best score across them.
   * @throws {ApiError} 404 when the document is absent for the tenant.
   */
  public async getQuizHistory(
    docId: DocumentId,
    limit: number = 20,
  ): Promise<QuizHistoryResponse> {
    return this.requestJson<QuizHistoryResponse>(
      `/v1/documents/${encodeURIComponent(docId)}/quiz/history?limit=${limit}`,
    );
  }

  /** List ingested documents, paginated (`GET /v1/documents`). */
  public async listDocuments(params: ListDocumentsParams = {}): Promise<DocumentListResponse> {
    const query = new URLSearchParams();
    if (params.page !== undefined) {
      query.set("page", String(params.page));
    }
    if (params.pageSize !== undefined) {
      query.set("page_size", String(params.pageSize));
    }
    if (params.domain !== undefined) {
      query.set("domain", params.domain);
    }
    const suffix = query.toString();
    const path = suffix.length > 0 ? `/v1/documents?${suffix}` : "/v1/documents";
    return this.requestJson<DocumentListResponse>(path);
  }

  /** Retrieve metadata for a single document (`GET /v1/documents/{id}`). */
  public async getDocument(id: DocumentId): Promise<Document> {
    return this.requestJson<Document>(`/v1/documents/${encodeURIComponent(id)}`);
  }

  /** Retrieve the extracted/pseudo TOC (`GET /v1/documents/{id}/toc`). */
  public async getDocumentToc(id: DocumentId): Promise<TocResponse> {
    return this.requestJson<TocResponse>(`/v1/documents/${encodeURIComponent(id)}/toc`);
  }

  /** Retrieve the generated self-study Q&A dataset (`GET /v1/documents/{id}/qa-dataset`). */
  public async getQaDataset(id: DocumentId): Promise<QaDatasetResponse> {
    return this.requestJson<QaDatasetResponse>(
      `/v1/documents/${encodeURIComponent(id)}/qa-dataset`,
    );
  }

  /** Export the personal data held for a document (`GET /v1/documents/{id}/data`). */
  public async exportDocumentData(id: DocumentId): Promise<DataAccessExport> {
    return this.requestJson<DataAccessExport>(`/v1/documents/${encodeURIComponent(id)}/data`);
  }

  /** Erase a document and all derived data (`DELETE /v1/documents/{id}`). */
  public async deleteDocument(id: DocumentId): Promise<void> {
    await this.requestJson<unknown>(`/v1/documents/${encodeURIComponent(id)}`, {
      method: "DELETE",
    });
  }

  /** Route a query to relevant sections, routing-only (`POST /v1/route`). */
  public async routeQuery(request: RouteRequest): Promise<RouteResponse> {
    return this.requestJson<RouteResponse>("/v1/route", {
      method: "POST",
      headers: { "Content-Type": JSON_CONTENT_TYPE },
      body: JSON.stringify(request),
    });
  }
}

/** Residency-region options surfaced in the upload form (IngestRequest enum). */
export const RESIDENCY_REGIONS: readonly ResidencyRegion[] = ["GLOBAL", "IN", "EU", "US"];
