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

/**
 * Sign-in gate for the SPA. The OAuth2 authorization-code flow (ADR-7) is
 * delegated to the external provider, so this screen accepts the resulting
 * bearer token (or an enterprise API key) directly, verifies it against the
 * live API, and establishes the local session. Without it a fresh deployment
 * has no way to authenticate — the app was unreachable for first-time users.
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
      className="mx-auto flex min-h-[calc(100vh-4rem)] w-full max-w-md flex-col justify-center px-md py-xl"
    >
      <h1 className="text-heading-2 font-bold text-text-primary">Sign in</h1>
      <p className="mt-sm text-body-sm text-text-secondary">
        Authenticate to upload documents, route queries, and stream cited answers.
      </p>

      <form onSubmit={handleSubmit} className="mt-lg" noValidate>
        <fieldset className="border-none p-0">
          <legend className="text-body-sm font-medium text-text-primary">
            Credential type
          </legend>
          <div className="mt-sm flex gap-sm" role="tablist" aria-label="Credential type">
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
                  "flex-1 rounded-md border px-md py-sm text-body-sm font-medium " +
                  (kind === tab.kind
                    ? "border-primary bg-primary text-text-on-primary"
                    : "border-border-subtle bg-surface text-text-secondary hover:border-primary")
                }
              >
                {tab.label}
              </button>
            ))}
          </div>
          <p className="mt-sm text-caption text-text-secondary">{activeHint}</p>
        </fieldset>

        <label htmlFor="credential-input" className="mt-lg block text-body-sm font-medium text-text-primary">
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
          className="mt-sm w-full rounded-md border border-border-subtle bg-surface px-md py-sm font-mono text-body-sm text-text-primary placeholder:text-text-secondary"
        />

        {error !== null ? (
          <p role="alert" className="mt-md rounded-md bg-surface-alt px-md py-sm text-body-sm text-error">
            {error}
          </p>
        ) : null}

        <div className="mt-lg">
          <Button type="submit" disabled={verifying} className="w-full">
            {verifying ? "Verifying…" : "Verify & sign in"}
          </Button>
        </div>
      </form>

      <p className="mt-xl text-caption text-text-secondary">
        Tokens stay in this browser tab's session storage and are never sent anywhere
        except this API.
      </p>
    </main>
  );
}
