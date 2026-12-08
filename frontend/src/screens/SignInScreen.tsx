import { useState, type FormEvent } from "react";
import type { ApiClient } from "@/api/client";
import { Button } from "@/components/Button";
import type { CredentialKind } from "@/config";

interface SignInScreenProps {
  /** Client used to verify the entered credential against the live API. */
  client: ApiClient;
  /** Called with the verified credential once the probe succeeds. */
  onSignedIn: (kind: CredentialKind, value: string) => void;
}

type Kind = CredentialKind;

const KIND_TABS: Array<{ kind: Kind; label: string; hint: string }> = [
  {
    kind: "jwt",
    label: "Personal",
    hint: "Bearer token for the personal tool — streaming, cited answers.",
  },
  {
    kind: "api_key",
    label: "Enterprise",
    hint: "X-API-Key for the routing API — scope before you search.",
  },
];

const HERO_POINTS = [
  {
    title: "Structure-aware routing",
    body: "Every question is routed to the sections that actually answer it — before vector search.",
  },
  {
    title: "Self-study datasets",
    body: "Upload a PDF and the system writes its own question/answer dataset, page by page.",
  },
  {
    title: "Cited, explainable answers",
    body: "Streamed answers cite exact sections, with a confidence meter and a why-this-scope panel.",
  },
];

/**
 * Sign-in gate for the SPA. The OAuth2 authorization-code flow (ADR-7) is
 * delegated to the external provider, so this screen accepts the resulting
 * bearer token (or an enterprise API key) directly, verifies it against the
 * live API, and establishes the local session. Without it a fresh deployment
 * has no way to authenticate — the app was unreachable for first-time users.
 *
 * The layout is a two-panel hero: the brand story on the left (gradient panel),
 * the credential form on the right, collapsing to a single column on mobile.
 *
 * @param client - The typed API client used for the verification probe.
 * @param onSignedIn - Called with the verified credential.
 */
export function SignInScreen({ client, onSignedIn }: SignInScreenProps): JSX.Element {
  const [kind, setKind] = useState<Kind>("jwt");
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    const trimmed = value.trim();
    if (trimmed.length === 0) {
      setError(
        kind === "jwt"
          ? "Paste the bearer token from your identity provider."
          : "Paste the API key issued by your administrator.",
      );
      return;
    }
    setVerifying(true);
    setError(null);
    try {
      await client.verifyCredential(kind, trimmed);
      onSignedIn(kind, trimmed);
    } catch {
      setError(
        kind === "jwt"
          ? "That token was rejected. Check that it is current and issued for this API."
          : "That API key was rejected. Check the key value and that it is still active.",
      );
    } finally {
      setVerifying(false);
    }
  }

  const activeHint = KIND_TABS.find((tab) => tab.kind === kind)?.hint ?? "";

  return (
    <main
      id="main-content"
      className="mx-auto grid w-full max-w-6xl grid-cols-1 items-center gap-2xl px-md py-xl lg:grid-cols-[1.1fr_1fr] lg:gap-xl lg:py-2xl"
    >
      {/* Brand panel — the product story, on the gradient. */}
      <section aria-label="Product introduction" className="order-2 lg:order-1">
        <p className="inline-flex items-center gap-sm rounded-full border border-border-subtle bg-surface px-md py-xs text-caption font-semibold text-accent">
          Smart Context RAG Optimizer
        </p>
        <h1 className="mt-md font-display text-heading-1 font-bold leading-tight text-text-primary">
          Ask your documents.{" "}
          <span className="hl-mark">Get cited answers.</span>
        </h1>
        <p className="mt-sm max-w-lg text-body text-text-secondary">
          The router reads your document's structure first, scopes retrieval to the
          sections that matter, and cuts context tokens by 40–70% — while improving
          answer accuracy.
        </p>
        <ul className="mt-lg flex list-none flex-col gap-md">
          {HERO_POINTS.map((point) => (
            <li key={point.title} className="flex items-start gap-md">
              <span
                aria-hidden="true"
                className="mt-xs h-6 w-6 shrink-0 rounded-full bg-gradient-brand text-center text-caption font-bold leading-6 text-text-on-primary"
              >
                ✓
              </span>
              <span>
                <span className="block text-body-sm font-semibold text-text-primary">
                  {point.title}
                </span>
                <span className="block text-body-sm text-text-secondary">{point.body}</span>
              </span>
            </li>
          ))}
        </ul>
      </section>

      {/* Credential card. */}
      <section
        aria-label="Sign in"
        className="order-1 lg:order-2 rounded-lg border border-border-subtle bg-surface p-lg shadow-elevation-2"
      >
        <h2 className="text-heading-3 font-bold text-text-primary">Sign in</h2>
        <p className="mt-xs text-body-sm text-text-secondary">
          Authenticate to upload documents, route queries, and stream cited answers.
        </p>

        <form onSubmit={handleSubmit} className="mt-lg" noValidate>
          <fieldset className="border-none p-0">
            <legend className="text-body-sm font-medium text-text-primary">
              Credential type
            </legend>
            <div
              className="mt-sm grid grid-cols-2 gap-xs rounded-md bg-surface-alt p-xs"
              role="tablist"
              aria-label="Credential type"
            >
              {KIND_TABS.map((tab) => (
                <button
                  key={tab.kind}
                  type="button"
                  role="tab"
                  aria-selected={kind === tab.kind}
                  onClick={() => {
                    setKind(tab.kind);
                    setError(null);
                  }}
                  className={
                    "min-h-[44px] rounded-sm px-md py-sm text-body-sm font-semibold transition-colors " +
                    (kind === tab.kind
                      ? "bg-surface text-primary shadow-elevation-1"
                      : "text-text-secondary hover:text-text-primary")
                  }
                >
                  {tab.label}
                </button>
              ))}
            </div>
            <p className="mt-sm text-caption text-text-secondary">{activeHint}</p>
          </fieldset>

          <label
            htmlFor="credential-input"
            className="mt-lg block text-body-sm font-medium text-text-primary"
          >
            {kind === "jwt" ? "Bearer token" : "API key"}
          </label>
          <input
            id="credential-input"
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={kind === "jwt" ? "eyJhbGciOi…" : "ak_live_…"}
            className="mt-sm min-h-[48px] w-full rounded-md border border-border-subtle bg-surface px-md py-sm font-mono text-body-sm text-text-primary shadow-inner outline-none transition-colors placeholder:text-text-secondary focus:border-primary"
          />

          {error !== null ? (
            <p
              role="alert"
              className="mt-md rounded-md border border-error bg-surface px-md py-sm text-body-sm text-error"
            >
              {error}
            </p>
          ) : null}

          <div className="mt-lg">
            <Button type="submit" disabled={verifying} className="w-full">
              {verifying ? "Verifying…" : "Verify & sign in"}
            </Button>
          </div>
        </form>

        <p className="mt-lg border-t border-border-subtle pt-md text-caption text-text-secondary">
          Tokens stay in this browser tab's session storage and are never sent anywhere
          except this API.
        </p>
      </section>
    </main>
  );
}
