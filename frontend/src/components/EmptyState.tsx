import type { ReactNode } from "react";

interface EmptyStateProps {
  heading: string;
  body: string;
  action?: ReactNode;
}

/**
 * EmptyState. Shown when a collection is empty (e.g. `DocumentListResponse.data
 * === []` or no chat messages yet). A calm hero: gradient orb illustration,
 * heading, supporting body, optional call-to-action.
 *
 * @param heading - Short empty-state title.
 * @param body - Supporting explanation.
 * @param action - Optional CTA element.
 */
export function EmptyState({ heading, body, action }: EmptyStateProps): JSX.Element {
  return (
    <div className="flex flex-col items-center gap-sm rounded-lg border border-border-subtle bg-surface px-lg py-2xl text-center shadow-elevation-1">
      <span
        aria-hidden="true"
        className="flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-brand text-heading-3 text-text-on-primary shadow-elevation-2"
      >
        ✦
      </span>
      <h2 className="mt-sm text-heading-3 font-bold text-text-primary">{heading}</h2>
      <p className="max-w-chat text-body text-text-secondary">{body}</p>
      {action !== undefined ? <div className="mt-sm">{action}</div> : null}
    </div>
  );
}
