import type { SessionCredential } from "@/config";
import { Button } from "@/components/Button";

interface AppHeaderProps {
  documentTitle?: string;
  /** The active session credential, when the user is signed in. */
  credential?: SessionCredential | null;
  /** Called when the user signs out; omitted on the sign-in screen. */
  onSignOut?: () => void;
}

/**
 * AppHeader. Top bar present on all screens. When a document is open its
 * `Document.title` is shown as context; when a session is established the
 * credential kind and a sign-out action are shown. The first Tab target is a
 * "Skip to content" link (GIGW v3.0).
 *
 * @param documentTitle - Active document title, if any.
 * @param credential - Active session credential, if any.
 * @param onSignOut - Sign-out handler, if a session is active.
 */
export function AppHeader({ documentTitle, credential, onSignOut }: AppHeaderProps): JSX.Element {
  return (
    <header className="flex h-16 items-center gap-md border-b border-border bg-surface px-md">
      <a href="#main-content" className="sr-only">
        Skip to content
      </a>
      <span className="text-body font-bold text-text-primary">RAG Refinement</span>
      {documentTitle !== undefined ? (
        <>
          <span aria-hidden="true" className="text-text-secondary">
            |
          </span>
          <span className="text-body-sm text-text-secondary truncate">{documentTitle}</span>
        </>
      ) : null}
      <div className="ml-auto flex items-center gap-md">
        {credential !== undefined && credential !== null ? (
          <>
            <span className="rounded-full border border-border-subtle px-sm py-xs text-caption text-text-secondary">
              {credential.kind === "api_key" ? "API key" : "JWT session"}
            </span>
            {onSignOut !== undefined ? (
              <Button variant="ghost" onClick={onSignOut} className="min-h-[36px] px-md py-xs text-body-sm">
                Sign out
              </Button>
            ) : null}
          </>
        ) : null}
      </div>
    </header>
  );
}
