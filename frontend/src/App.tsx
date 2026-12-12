import { useMemo, useState } from "react";
import { ApiClient } from "@/api/client";
import type { Document } from "@/api/types";
import { AppHeader } from "@/components/AppHeader";
import { UploadLibraryScreen } from "@/screens/UploadLibraryScreen";
import { DocumentViewScreen } from "@/screens/DocumentViewScreen";
import { ChatScreen } from "@/screens/ChatScreen";
import { SignInScreen } from "@/screens/SignInScreen";
import { AccountScreen } from "@/saas/AccountScreen";
import { AuthScreen } from "@/saas/AuthScreen";
import { createSaasClient } from "@/saas/api";
import {
  apiBaseUrl,
  clearSessionCredential,
  getSessionCredential,
  storeSessionCredential,
  type SessionCredential,
} from "@/config";

/** Which top-level screen is active. */
type View =
  | { name: "library" }
  | { name: "document"; doc: Document }
  | { name: "chat"; doc: Document }
  | { name: "account" };

/** How an unauthenticated visitor proves who they are. */
type Gate = "account" | "token";

/** Resolve a document's display title, falling back to its id. */
function titleOf(doc: Document): string {
  return doc.title ?? doc.doc_id;
}

/**
 * Application shell for the personal-tool SPA. Owns lightweight view state
 * (library -> document -> chat) and constructs a single {@link ApiClient} bound
 * to the configured base URL and the session credential provider (ADR-7).
 * Unauthenticated visitors land on the sign-in gate: the OAuth2 flow is
 * delegated to the external provider, so the gate accepts the resulting bearer
 * token (or an enterprise API key), verifies it against the live API, and
 * establishes the session. Routing is intentionally state-based - the SPA has
 * no deep-linking requirement in MVP.
 */
export function App(): JSX.Element {
  const [credential, setCredential] = useState<SessionCredential | null>(() =>
    getSessionCredential(),
  );
  const [view, setView] = useState<View>({ name: "library" });
  const [gate, setGate] = useState<Gate>("account");

  const client = useMemo(
    () => new ApiClient({ baseUrl: apiBaseUrl(), getCredential: getSessionCredential }),
    [],
  );

  function handleSignedIn(kind: SessionCredential["kind"], value: string): void {
    storeSessionCredential({ kind, value });
    setCredential({ kind, value });
    setView({ name: "library" });
  }

  // The SaaS surface (accounts, usage, billing) authenticates with the JWT the
  // API issues, not with the legacy external-OAuth token (ADR-0007, superseded by
  // self-serve identity in ADR-0008).
  const saas = useMemo(
    () =>
      createSaasClient({
        baseUrl: apiBaseUrl(),
        getToken: () => getSessionCredential()?.value ?? null,
      }),
    [],
  );

  function handleTokens(tokens: { access_token: string }): void {
    handleSignedIn("jwt", tokens.access_token);
  }

  function handleSignOut(): void {
    clearSessionCredential();
    setCredential(null);
    setView({ name: "library" });
  }

  const headerTitle =
    view.name === "document" || view.name === "chat" ? titleOf(view.doc) : undefined;

  return (
    <div className="min-h-screen bg-surface">
      <AppHeader
        {...(headerTitle === undefined ? {} : { documentTitle: headerTitle })}
        {...(credential === null ? {} : { credential, onSignOut: handleSignOut })}
      />
      {credential === null && gate === "account" ? (
        <AuthScreen
          onLogin={saas.login}
          onSignup={async (email: string, password: string, organization: string) => {
            await saas.signup(email, password, organization);
          }}
          onAuthenticated={handleTokens}
        />
      ) : null}
      {credential === null && gate === "token" ? (
        <>
          <SignInScreen client={client} onSignedIn={handleSignedIn} />
          <p className="mx-auto max-w-md px-6 text-center text-caption text-text-secondary">
            <button type="button" className="underline" onClick={() => setGate("account")}>
              Back to email sign-in
            </button>
          </p>
        </>
      ) : null}
      {credential === null && gate === "account" ? (
        <p className="mx-auto max-w-md px-6 text-center text-caption text-text-secondary">
          Connecting an enterprise IdP?{" "}
          <button type="button" className="underline" onClick={() => setGate("token")}>
            Sign in with a token
          </button>
        </p>
      ) : null}
      {credential !== null ? (
        <nav aria-label="Primary" className="mx-auto flex max-w-3xl gap-md px-6 pt-6">
          <button
            type="button"
            className="text-caption text-text-secondary underline-offset-4 hover:underline"
            onClick={() => setView({ name: "library" })}
          >
            Documents
          </button>
          <button
            type="button"
            className="text-caption text-text-secondary underline-offset-4 hover:underline"
            onClick={() => setView({ name: "account" })}
          >
            Account &amp; usage
          </button>
        </nav>
      ) : null}
      {credential !== null && view.name === "account" ? (
        <AccountScreen
          loadUsage={saas.usage}
          loadPlans={saas.planCatalogue}
          loadKeys={saas.listKeys}
          createKey={saas.createKey}
          revokeKey={saas.revokeKey}
          startCheckout={async (planId: string) => (await saas.checkout(planId)).checkout_url}
          openPortal={async () => (await saas.portal()).url}
        />
      ) : null}
      {credential !== null && view.name === "library" ? (
        <UploadLibraryScreen
          client={client}
          onOpenDocument={(doc) => setView({ name: "document", doc })}
        />
      ) : null}
      {credential !== null && view.name === "document" ? (
        <DocumentViewScreen
          client={client}
          documentId={view.doc.doc_id}
          documentTitle={titleOf(view.doc)}
          onStartChat={() => setView({ name: "chat", doc: view.doc })}
        />
      ) : null}
      {credential !== null && view.name === "chat" ? (
        <ChatScreen
          client={client}
          documentId={view.doc.doc_id}
          documentTitle={titleOf(view.doc)}
        />
      ) : null}
    </div>
  );
}
