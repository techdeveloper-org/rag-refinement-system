import { useCallback, useEffect, useState } from "react";
import type { ApiKeyCreated, ApiKeyView, Plan, UsageLine, UsageSummary } from "@/saas/api";
import { messageOf } from "@/saas/api";

/** Props for {@link AccountScreen}. */
export interface AccountScreenProps {
  loadUsage: () => Promise<UsageSummary>;
  loadPlans: () => Promise<Plan[]>;
  loadKeys: () => Promise<ApiKeyView[]>;
  createKey: (name: string) => Promise<ApiKeyCreated>;
  revokeKey: (keyId: string) => Promise<void>;
  startCheckout: (planId: string) => Promise<string>;
  openPortal: () => Promise<string>;
}

/** Percentage used, capped for the bar width. */
export function usedPercent(line: UsageLine): number {
  if (line.limit === null || line.limit <= 0) {
    return 0;
  }
  return Math.min(100, Math.round((line.used / line.limit) * 100));
}

/** Format USD cents-free for display. */
function usd(value: number): string {
  return `$${value.toFixed(value < 1 ? 3 : 0)}`;
}

/**
 * Account, usage and billing screen: current plan, quota bars, API key
 * management (plaintext shown exactly once) and upgrade. This is the screen the
 * self-serve funnel lands on after the 429 upgrade prompt (Phase 5.5).
 */
export function AccountScreen(props: AccountScreenProps): JSX.Element {
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [plans, setPlans] = useState<Plan[]>([]);
  const [keys, setKeys] = useState<ApiKeyView[]>([]);
  const [freshKey, setFreshKey] = useState<ApiKeyCreated | null>(null);
  const [keyName, setKeyName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async (): Promise<void> => {
    setError(null);
    try {
      const [nextUsage, nextPlans, nextKeys] = await Promise.all([
        props.loadUsage(),
        props.loadPlans(),
        props.loadKeys(),
      ]);
      setUsage(nextUsage);
      setPlans(nextPlans);
      setKeys(nextKeys);
    } catch (caught: unknown) {
      setError(messageOf(caught));
    }
  }, [props]);

  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function handleCreateKey(): Promise<void> {
    setBusy(true);
    setError(null);
    try {
      const created = await props.createKey(keyName.trim().length > 0 ? keyName.trim() : "default");
      setFreshKey(created);
      setKeyName("");
      setKeys(await props.loadKeys());
    } catch (caught: unknown) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function handleRevoke(keyId: string): Promise<void> {
    setBusy(true);
    try {
      await props.revokeKey(keyId);
      setKeys(await props.loadKeys());
    } catch (caught: unknown) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  }

  async function go(url: Promise<string>): Promise<void> {
    setError(null);
    try {
      const target = await url;
      globalThis.location?.assign(target);
    } catch (caught: unknown) {
      setError(messageOf(caught));
    }
  }

  const currentPlan = plans.find((plan) => plan.plan_id === usage?.plan_id);

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-8 px-6 py-12">
      <header>
        <h1 className="text-2xl font-semibold text-text-primary">Account</h1>
        <p className="mt-1 text-sm text-text-secondary">
          {currentPlan !== undefined
            ? `You are on ${currentPlan.name} (${usd(currentPlan.price_usd_month)}/month).`
            : "Loading plan…"}
        </p>
      </header>

      {error !== null ? (
        <p role="alert" className="rounded bg-fallback-soft px-3 py-2 text-sm text-danger">
          {error}
        </p>
      ) : null}

      <section aria-labelledby="usage-heading" className="flex flex-col gap-4">
        <h2 id="usage-heading" className="text-lg font-medium text-text-primary">
          This billing period
        </h2>
        {usage === null ? <p className="text-sm text-text-secondary">Loading usage…</p> : null}
        {usage?.lines.map((line) => (
          <div key={line.metric} className="flex flex-col gap-1">
            <div className="flex justify-between text-sm">
              <span className="capitalize text-text-primary">{line.metric.replace(/_/g, " ")}</span>
              <span className="text-text-secondary">
                {line.used.toLocaleString()}
                {line.limit === null ? " / unlimited" : ` / ${line.limit.toLocaleString()}`}
              </span>
            </div>
            <div
              className="h-2 w-full overflow-hidden rounded bg-surface-alt"
              role="progressbar"
              aria-valuenow={usedPercent(line)}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className={`h-full ${usedPercent(line) >= 100 ? "bg-error" : "bg-accent"}`}
                style={{ width: `${usedPercent(line)}%` }}
              />
            </div>
          </div>
        ))}
        {usage?.estimated_overage_usd !== undefined && usage.estimated_overage_usd > 0 ? (
          <p className="text-sm text-text-primary">
            Estimated overage this period: {usd(usage.estimated_overage_usd)}
          </p>
        ) : null}
      </section>

      <section aria-labelledby="keys-heading" className="flex flex-col gap-3">
        <h2 id="keys-heading" className="text-lg font-medium text-text-primary">
          API keys
        </h2>
        <div className="flex gap-2">
          <input
            className="flex-1 rounded border border-border px-3 py-2 text-sm"
            placeholder="Key name (e.g. staging)"
            value={keyName}
            onChange={(event) => setKeyName(event.target.value)}
          />
          <button
            type="button"
            className="rounded bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-50"
            onClick={() => void handleCreateKey()}
            disabled={busy}
          >
            Create key
          </button>
        </div>

        {freshKey !== null ? (
          <div className="rounded border border-border bg-surface-alt px-3 py-2 text-sm">
            <p className="font-medium text-text-primary">Copy it now — it is shown once.</p>
            <code className="mt-1 block break-all font-mono text-xs text-text-primary">{freshKey.api_key}</code>
          </div>
        ) : null}

        <ul className="divide-y divide-border rounded border border-border">
          {keys.map((key) => (
            <li key={key.key_id} className="flex items-center justify-between px-3 py-2 text-sm">
              <span className="text-text-primary">
                {key.name ?? "unnamed"}{" "}
                <span className="font-mono text-xs text-text-secondary">{key.prefix ?? ""}</span>
              </span>
              {key.active ? (
                <button
                  type="button"
                  className="text-danger underline disabled:opacity-50"
                  onClick={() => void handleRevoke(key.key_id)}
                  disabled={busy}
                >
                  Revoke
                </button>
              ) : (
                <span className="text-text-secondary">revoked</span>
              )}
            </li>
          ))}
          {keys.length === 0 ? (
            <li className="px-3 py-2 text-sm text-text-secondary">No keys yet.</li>
          ) : null}
        </ul>
      </section>

      <section aria-labelledby="plan-heading" className="flex flex-col gap-3">
        <h2 id="plan-heading" className="text-lg font-medium text-text-primary">
          Plan
        </h2>
        <div className="grid gap-3 sm:grid-cols-3">
          {plans.map((plan) => {
            const current = plan.plan_id === usage?.plan_id;
            return (
              <div
                key={plan.plan_id}
                className={`flex flex-col gap-1 rounded border px-3 py-3 ${
                  current ? "border-accent" : "border-border"
                }`}
              >
                <p className="font-medium text-text-primary">{plan.name}</p>
                <p className="text-sm text-text-secondary">{usd(plan.price_usd_month)}/month</p>
                <p className="text-xs text-text-secondary">
                  {plan.included_answers.toLocaleString()} answers ·{" "}
                  {plan.included_documents.toLocaleString()} documents
                </p>
                {current ? (
                  <span className="mt-2 text-xs font-medium text-accent">Current plan</span>
                ) : (
                  <button
                    type="button"
                    className="mt-2 rounded border border-accent px-3 py-1 text-xs text-accent"
                    onClick={() => void go(props.startCheckout(plan.plan_id))}
                  >
                    Choose {plan.name}
                  </button>
                )}
              </div>
            );
          })}
        </div>
        <button
          type="button"
          className="self-start text-sm text-accent underline"
          onClick={() => void go(props.openPortal())}
        >
          Manage payment method & invoices
        </button>
      </section>
    </main>
  );
}
