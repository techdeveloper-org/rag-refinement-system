/**
 * Thin client for the self-serve account, metering and billing endpoints
 * (Phase 5.5). Deliberately framework-free: plain `fetch` plus typed results, so
 * every screen shares one error shape (RFC 7807 problem documents).
 */

import { apiBaseUrl } from "@/config";

/** RFC 7807 problem document returned by the API for 4xx/5xx. */
export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string;
  [key: string]: unknown;
}

/** A billing/membership plan as exposed by `GET /v1/plans`. */
export interface Plan {
  plan_id: string;
  name: string;
  price_usd_month: number;
  included_routing_calls: number;
  included_answers: number;
  included_documents: number;
  max_pages_per_document: number;
  max_upload_bytes: number;
  overage_per_routing_call_usd: number;
}

/** One row of `GET /v1/usage`. */
export interface UsageLine {
  metric: string;
  used: number;
  limit: number | null;
  overage: number;
  unit?: string;
}

/** Response of `GET /v1/usage`. */
export interface UsageSummary {
  tenant_id: string;
  plan_id: string;
  period_start: string;
  period_end: string;
  lines: UsageLine[];
  estimated_overage_usd?: number;
}

/** An API key as listed (never the plaintext). */
export interface ApiKeyView {
  key_id: string;
  name?: string | null;
  prefix?: string | null;
  created_at: string;
  last_used_at?: string | null;
  active: boolean;
}

/** Returned once on creation — the only time the plaintext is available. */
export interface ApiKeyCreated {
  key_id: string;
  api_key: string;
  prefix: string;
}

/** Tokens returned by login/refresh. */
export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

/** Raised for any non-2xx response, carrying the problem document. */
export class ApiError extends Error {
  readonly problem: Problem;

  constructor(problem: Problem) {
    super(problem.title);
    this.name = "ApiError";
    this.problem = problem;
  }
}

/** Options shared by every call. */
export interface SaasClientOptions {
  baseUrl?: string;
  /** Returns the current bearer token, or null. */
  getToken?: () => string | null;
  /** Injected for tests. */
  fetchImpl?: typeof fetch;
}

const JSON_HEADERS = { "Content-Type": "application/json", Accept: "application/json" };

/**
 * Build a typed call against the SaaS surface.
 *
 * @param options - Base URL, token accessor and fetch implementation.
 * @returns An object with one method per endpoint used by the screens.
 */
export function createSaasClient(options: SaasClientOptions = {}) {
  const base = options.baseUrl ?? apiBaseUrl();
  const doFetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  const getToken = options.getToken ?? (() => null);

  async function call<T>(
    method: string,
    path: string,
    body?: unknown,
  ): Promise<T> {
    const token = getToken();
    const headers: Record<string, string> = { ...JSON_HEADERS };
    if (token !== null) {
      headers["Authorization"] = `Bearer ${token}`;
    }
    const response = await doFetch(`${base}${path}`, {
      method,
      headers,
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    if (!response.ok) {
      let problem: Problem = {
        type: "about:blank",
        title: `HTTP ${response.status}`,
        status: response.status,
      };
      try {
        const parsed = (await response.json()) as Partial<Problem>;
        problem = { ...problem, ...parsed, status: response.status };
      } catch {
        // Non-JSON body (proxy error page): keep the generic problem.
      }
      throw new ApiError(problem);
    }
    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  return {
    planCatalogue: () => call<Plan[]>("GET", "/v1/plans"),

    signup: (email: string, password: string, orgName: string) =>
      call<{ tenant_id: string; user_id: string; verification_required: boolean }>(
        "POST",
        "/v1/auth/signup",
        { email, password, organization_name: orgName },
      ),

    login: (email: string, password: string) =>
      call<TokenPair>("POST", "/v1/auth/login", { email, password }),

    logout: (refreshToken: string) =>
      call<void>("POST", "/v1/auth/logout", { refresh_token: refreshToken }),

    me: () =>
      call<{ user_id: string; email: string; role: string; tenant_id: string; plan_id: string }>(
        "GET",
        "/v1/auth/me",
      ),

    usage: () => call<UsageSummary>("GET", "/v1/usage"),

    listKeys: () => call<ApiKeyView[]>("GET", "/v1/api-keys"),

    createKey: (name: string) =>
      call<ApiKeyCreated>("POST", "/v1/api-keys", { name }),

    revokeKey: (keyId: string) => call<void>("DELETE", `/v1/api-keys/${keyId}`),

    /** Returns the hosted-checkout URL to redirect the browser to. */
    checkout: (planId: string) =>
      call<{ checkout_url: string }>("POST", "/v1/billing/checkout", { plan_id: planId }),

    /** Returns the provider's customer-portal URL (cards, invoices, cancel). */
    portal: () => call<{ url: string }>("POST", "/v1/billing/portal", {}),
  };
}

/** Human-readable message for an error thrown by the client. */
export function messageOf(error: unknown): string {
  if (error instanceof ApiError) {
    return error.problem.detail ?? error.problem.title;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Unexpected error";
}
