import { messageOf } from "@/saas/api";

/** Shape of the 429 body the metering middleware returns (RFC 7807 + extras). */
export interface QuotaProblemBody {
  type?: string;
  title?: string;
  status?: number;
  detail?: string;
  plan_id?: string;
  limit?: number;
  used?: number;
  reset_at?: string;
  upgrade_url?: string;
}

/**
 * Detect the quota problem type without importing the whole client, so any
 * screen can render the upgrade banner from a caught error.
 *
 * @param error - Anything thrown by a fetch call.
 * @returns The quota details, or null when the error is something else.
 */
export function quotaFrom(error: unknown): QuotaProblemBody | null {
  const problem = (error as { problem?: QuotaProblemBody } | null)?.problem;
  if (problem === undefined || problem === null) {
    return null;
  }
  if (problem.status !== 429 || problem.type !== "https://errors.rag-refinement.dev/quota-exceeded") {
    return null;
  }
  return problem;
}

/** Props for {@link QuotaBanner}. */
export interface QuotaBannerProps {
  quota: QuotaProblemBody;
  /** Navigation hook; defaults to a full-page assignment. */
  onUpgrade?: (url: string) => void;
}

/**
 * The upgrade prompt shown when a plan limit is hit. It names the limit, the
 * usage that produced it and when it resets — the four things a customer needs
 * to decide whether to wait or to pay.
 */
export function QuotaBanner({ quota, onUpgrade }: QuotaBannerProps): JSX.Element {
  const upgradeUrl = quota.upgrade_url ?? "/account";
  const reset =
    quota.reset_at === undefined
      ? null
      : new Date(quota.reset_at).toLocaleDateString(undefined, {
          month: "short",
          day: "numeric",
        });

  return (
    <div role="alert" className="flex flex-col gap-2 rounded border border-warning bg-fallback-soft px-4 py-3">
      <p className="font-medium text-text-primary">
        You have reached your {quota.plan_id ?? "current"} plan limit
      </p>
      <p className="text-sm text-text-primary">
        {quota.used?.toLocaleString() ?? "?"} of {quota.limit?.toLocaleString() ?? "?"} used
        {reset === null ? "" : ` · resets ${reset}`}.
      </p>
      <button
        type="button"
        className="self-start rounded bg-accent px-3 py-1.5 text-sm font-medium text-white"
        onClick={() => {
          if (onUpgrade !== undefined) {
            onUpgrade(upgradeUrl);
          } else {
            globalThis.location?.assign(upgradeUrl);
          }
        }}
      >
        Upgrade plan
      </button>
    </div>
  );
}

export { messageOf };
