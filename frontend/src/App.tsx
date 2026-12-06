import { useMemo, useState } from "react";
import { ApiClient } from "@/api/client";
import type { Document } from "@/api/types";
import { AppHeader } from "@/components/AppHeader";
import { UploadLibraryScreen } from "@/screens/UploadLibraryScreen";
import { DocumentViewScreen } from "@/screens/DocumentViewScreen";
import { ChatScreen } from "@/screens/ChatScreen";
import { SignInScreen } from "@/screens/SignInScreen";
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
  | { name: "chat"; doc: Document };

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

  const client = useMemo(
    () => new ApiClient({ baseUrl: apiBaseUrl(), getCredential: getSessionCredential }),
    [],
  );

  function handleSignedIn(kind: SessionCredential["kind"], value: string): void {
    storeSessionCredential({ kind, value });
    setCredential({ kind, value });
    setView({ name: "library" });
  }

  function handleSignOut(): void {
    clearSessionCredential();
    setCredential(null);
    setView({ name: "library" });
  }

  const headerTitle = view.name === "library" ? undefined : titleOf(view.doc);

  return (
    <div className="min-h-screen bg-surface">
      <AppHeader
        {...(headerTitle === undefined ? {} : { documentTitle: headerTitle })}
        {...(credential === null ? {} : { credential, onSignOut: handleSignOut })}
      />
      {credential === null ? (
        <SignInScreen client={client} onSignedIn={handleSignedIn} />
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
