/**
 * Thin, typed client for the RAG Refinement routing API.
 *
 * No runtime dependencies (Node 18+ `fetch`), retries with jitter on transient
 * failures, and a typed `ApiError` carrying the RFC 7807 problem document.
 *
 * ```ts
 * const client = new RagRefinementClient({ apiKey: process.env.RAG_API_KEY! });
 * const result = await client.route({ documentId: "doc_123", query: "Refund window?" });
 * const scope = result.routedScope(); // ["sec_ab12", ...]
 * ```
 */

export interface ClientOptions {
  apiKey: string;
  baseUrl?: string;
  timeoutMs?: number;
  maxRetries?: number;
  fetchImpl?: typeof fetch;
}

export interface RelevantSection {
  sectionId: string;
  title?: string;
  pageStart?: number;
  pageEnd?: number;
  confidence: number;
  documentId?: string;
}

export interface RouteResult {
  relevantSections: RelevantSection[];
  pageRanges: Array<[number, number]>;
  confidence: number[];
  fallback: boolean;
  rationale: string;
  queryId?: string;
  raw: Record<string, unknown>;
  /** Section ids to filter your vector store by. */
  routedScope(): string[];
  /** Every page covered by the routed sections. */
  pageNumbers(): Set<number>;
}

export interface RouteParams {
  query: string;
  documentId?: string;
  documentIds?: string[];
  collectionId?: string;
  confidenceThreshold?: number;
  maxSections?: number;
  rerank?: boolean;
  idempotencyKey?: string;
}

const RETRY_STATUS = new Set([408, 409, 425, 429, 500, 502, 503, 504]);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly problem: Record<string, unknown>;

  constructor(status: number, problem: Record<string, unknown>) {
    const code = String(problem.code ?? "UNKNOWN");
    const detail = String(problem.detail ?? problem.title ?? "request failed");
    const hint =
      code === "QUOTA_EXCEEDED"
        ? ` (plan=${String(problem.plan)} used=${String(problem.used)}/${String(problem.limit)}, upgrade: ${String(problem.upgrade_url)})`
        : "";
    super(`${status} ${code}: ${detail}${hint}`);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.problem = problem;
  }
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

export class RagRefinementClient {
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ClientOptions) {
    if (!options.apiKey) throw new Error("apiKey is required");
    this.apiKey = options.apiKey;
    this.baseUrl = (options.baseUrl ?? "https://api.rag-refinement.example.com").replace(/\/$/, "");
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.maxRetries = options.maxRetries ?? 3;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  private async request(
    method: string,
    path: string,
    body?: unknown,
    idempotencyKey?: string,
  ): Promise<Record<string, unknown>> {
    const headers: Record<string, string> = {
      "X-API-Key": this.apiKey,
      "User-Agent": "rag-refinement-js/0.1.0",
    };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;

    let lastError: unknown;
    for (let attempt = 0; attempt <= this.maxRetries; attempt += 1) {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      try {
        const response = await this.fetchImpl(`${this.baseUrl}${path}`, {
          method,
          headers,
          body: body === undefined ? undefined : JSON.stringify(body),
          signal: controller.signal,
        });
        if (RETRY_STATUS.has(response.status) && attempt < this.maxRetries) {
          const retryAfter = Number(response.headers.get("retry-after") ?? "0");
          const delay = retryAfter > 0 ? retryAfter * 1000 : Math.min(8000, 400 * 2 ** attempt);
          await sleep(delay + Math.random() * 200);
          continue;
        }
        const text = await response.text();
        const parsed = text ? (JSON.parse(text) as Record<string, unknown>) : {};
        if (response.status >= 400) throw new ApiError(response.status, parsed);
        return parsed;
      } catch (error) {
        if (error instanceof ApiError) throw error;
        lastError = error;
        if (attempt === this.maxRetries) break;
        await sleep(Math.min(8000, 400 * 2 ** attempt) + Math.random() * 200);
      } finally {
        clearTimeout(timer);
      }
    }
    throw new ApiError(0, { code: "NETWORK_ERROR", detail: String(lastError) });
  }

  /** Route a query to document sections. */
  async route(params: RouteParams): Promise<RouteResult> {
    const body: Record<string, unknown> = {
      query: params.query,
      confidence_threshold: params.confidenceThreshold ?? 0.7,
      max_sections: params.maxSections ?? 3,
      rerank: params.rerank ?? false,
    };
    if (params.collectionId) body.collection_id = params.collectionId;
    else if (params.documentIds?.length) body.document_ids = params.documentIds;
    else if (params.documentId) body.document_id = params.documentId;
    else throw new Error("one of documentId, documentIds or collectionId is required");

    const payload = await this.request("POST", "/v1/route", body, params.idempotencyKey);
    const rawSections = (payload.relevant_sections as unknown[] | undefined) ?? [];
    const confidences = (payload.confidence as number[] | undefined) ?? [];
    const sections: RelevantSection[] = rawSections.map((entry, index) => {
      const id = typeof entry === "string" ? entry : String((entry as Record<string, unknown>).section_id ?? "");
      return { sectionId: id, confidence: confidences[index] ?? 0 };
    });
    const pageRanges = ((payload.page_ranges as Array<[number, number]> | undefined) ?? []).map(
      ([start, end]) => [start, end] as [number, number],
    );
    return {
      relevantSections: sections,
      pageRanges,
      confidence: confidences,
      fallback: Boolean(payload.fallback),
      rationale: String(payload.rationale ?? ""),
      queryId: payload.query_id as string | undefined,
      raw: payload,
      routedScope: () => sections.map((section) => section.sectionId),
      pageNumbers: () => {
        const pages = new Set<number>();
        for (const [start, end] of pageRanges) {
          for (let page = start; page <= end; page += 1) pages.add(page);
        }
        return pages;
      },
    };
  }

  /** Service health. */
  async health(): Promise<Record<string, unknown>> {
    return this.request("GET", "/health");
  }
}
