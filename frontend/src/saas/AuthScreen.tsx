import { useState } from "react";
import type { TokenPair } from "@/saas/api";
import { messageOf } from "@/saas/api";

/** Props for {@link AuthScreen}. */
interface AuthScreenProps {
  /** Sign in with email + password. */
  onLogin: (email: string, password: string) => Promise<TokenPair>;
  /** Create an account; the API returns nothing to store yet (verify email). */
  onSignup: (email: string, password: string, organization: string) => Promise<void>;
  /** Called with the token pair after a successful login. */
  onAuthenticated: (tokens: TokenPair) => void;
}

type Mode = "signin" | "signup";

const MIN_PASSWORD = 12;

/**
 * Self-serve entry point: sign in or create an organization. Replaces the
 * external-OAuth gate for SaaS tenants (the OAuth path stays for the legacy
 * personal tool).
 */
export function AuthScreen({ onLogin, onSignup, onAuthenticated }: AuthScreenProps): JSX.Element {
  const [mode, setMode] = useState<Mode>("signin");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [organization, setOrganization] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const passwordTooShort = mode === "signup" && password.length > 0 && password.length < MIN_PASSWORD;

  async function handleSubmit(event: React.FormEvent): Promise<void> {
    event.preventDefault();
    setError(null);
    setNotice(null);
    if (passwordTooShort) {
      return;
    }
    setBusy(true);
    try {
      if (mode === "signin") {
        const tokens = await onLogin(email, password);
        onAuthenticated(tokens);
      } else {
        await onSignup(email, password, organization);
        setNotice("Check your inbox for the verification link, then sign in.");
        setMode("signin");
      }
    } catch (caught: unknown) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="mx-auto flex max-w-md flex-col gap-6 px-6 py-16">
      <div>
        <h1 className="text-2xl font-semibold text-text-primary">
          {mode === "signin" ? "Sign in" : "Create your organization"}
        </h1>
        <p className="mt-2 text-sm text-text-secondary">
          {mode === "signin"
            ? "Use your work email and password."
            : "Free plan includes 50 answered questions. No card required."}
        </p>
      </div>

      <form className="flex flex-col gap-4" onSubmit={(event) => void handleSubmit(event)}>
        {mode === "signup" ? (
          <label className="flex flex-col gap-1 text-sm text-text-primary">
            Organization
            <input
              className="min-h-[44px] rounded border border-border px-3 py-2"
              value={organization}
              onChange={(event) => setOrganization(event.target.value)}
              required
              autoComplete="organization"
            />
          </label>
        ) : null}

        <label className="flex flex-col gap-1 text-sm text-text-primary">
          Email
          <input
            className="min-h-[44px] rounded border border-border px-3 py-2"
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            required
            autoComplete="email"
          />
        </label>

        <label className="flex flex-col gap-1 text-sm text-text-primary">
          Password
          <input
            className="min-h-[44px] rounded border border-border px-3 py-2"
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            required
            autoComplete={mode === "signin" ? "current-password" : "new-password"}
            {...(mode === "signup" ? { minLength: MIN_PASSWORD } : {})}
          />
          {mode === "signup" ? (
            <span className="text-xs text-text-secondary">At least {MIN_PASSWORD} characters.</span>
          ) : null}
        </label>

        {error !== null ? (
          <p role="alert" className="rounded bg-fallback-soft px-3 py-2 text-sm text-danger">
            {error}
          </p>
        ) : null}
        {notice !== null ? (
          <p role="status" className="rounded bg-success-soft px-3 py-2 text-sm text-text-primary">
            {notice}
          </p>
        ) : null}

        <button
          type="submit"
          className="min-h-[44px] rounded bg-accent px-4 py-2 font-medium text-white disabled:opacity-50"
          disabled={busy || passwordTooShort}
        >
          {busy ? "Working…" : mode === "signin" ? "Sign in" : "Create account"}
        </button>
      </form>

      <button
        type="button"
        className="text-sm text-accent underline"
        onClick={() => {
          setMode(mode === "signin" ? "signup" : "signin");
          setError(null);
          setNotice(null);
        }}
      >
        {mode === "signin" ? "Need an account? Sign up" : "Already have an account? Sign in"}
      </button>
    </main>
  );
}
