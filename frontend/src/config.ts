/**
 * Runtime configuration sourced from Vite environment variables (12-factor;
 * never hardcode secrets). The JWT bearer token is read from session storage,
 * populated by the OAuth2 authorization-code flow (ADR-7) which is delegated to
 * the external provider, not implemented in this SPA.
 */

const TOKEN_STORAGE_KEY = "rag_refinement_jwt";
const CRED_KIND_STORAGE_KEY = "rag_refinement_cred_kind";

/** The kind of credential the session is authenticated with. */
export type CredentialKind = "jwt" | "api_key";

/** A stored session credential: which kind it is and its raw value. */
export interface SessionCredential {
  kind: CredentialKind;
  value: string;
}

/** Resolve the API base URL from the build-time env, defaulting to local dev. */
export function apiBaseUrl(): string {
  const fromEnv = import.meta.env["VITE_API_BASE_URL"];
  return typeof fromEnv === "string" && fromEnv.length > 0 ? fromEnv : "http://localhost:8000";
}

/**
 * Read the current session credential (JWT or API key) from session storage.
 *
 * @returns The credential, or null when no session is established.
 */
export function getSessionCredential(): SessionCredential | null {
  try {
    const value = globalThis.sessionStorage?.getItem(TOKEN_STORAGE_KEY) ?? null;
    if (value === null || value.length === 0) {
      return null;
    }
    const kind = globalThis.sessionStorage?.getItem(CRED_KIND_STORAGE_KEY);
    return { kind: kind === "api_key" ? "api_key" : "jwt", value };
  } catch {
    return null;
  }
}

/**
 * Read the current JWT bearer token from session storage (legacy view over
 * {@link getSessionCredential}; kept for the personal-tool code paths).
 *
 * @returns The token string, or null when no JWT session is established.
 */
export function getSessionToken(): string | null {
  const credential = getSessionCredential();
  return credential !== null && credential.kind === "jwt" ? credential.value : null;
}

/** Persist a session credential to session storage. */
export function storeSessionCredential(credential: SessionCredential): void {
  try {
    globalThis.sessionStorage?.setItem(TOKEN_STORAGE_KEY, credential.value);
    globalThis.sessionStorage?.setItem(CRED_KIND_STORAGE_KEY, credential.kind);
  } catch {
    // Storage unavailable (private mode / SSR): credential simply not persisted.
  }
}

/** Clear the session credential (sign out). */
export function clearSessionCredential(): void {
  try {
    globalThis.sessionStorage?.removeItem(TOKEN_STORAGE_KEY);
    globalThis.sessionStorage?.removeItem(CRED_KIND_STORAGE_KEY);
  } catch {
    // Storage unavailable: nothing to clear.
  }
}

/** Persist a JWT bearer token to session storage (post OAuth2 redirect). */
export function setSessionToken(token: string): void {
  storeSessionCredential({ kind: "jwt", value: token });
}
