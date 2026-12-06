import type { IngestProgressEvent } from "@/api/types";

/** The visible pipeline stages, in execution order. */
const STEPS = [
  { key: "parse", label: "Reading PDF" },
  { key: "toc", label: "Detecting structure" },
  { key: "sections", label: "Saving sections" },
  { key: "embedding", label: "Embedding chunks" },
  { key: "indexing", label: "Indexing vectors" },
  { key: "qa_dataset", label: "Writing study set" },
] as const;

function detailFor(event: IngestProgressEvent): string {
  if (event.step === "parse" && event.page_count !== undefined) {
    return `${event.page_count} pages`;
  }
  if (event.step === "toc" && event.sections !== undefined) {
    return event.fallback_only ? "full-document mode" : `${event.sections} sections`;
  }
  if (event.step === "sections" && event.sections !== undefined) {
    return `${event.sections} saved`;
  }
  if ((event.step === "embedding" || event.step === "indexing") && event.chunks !== undefined) {
    return `${event.chunks} chunks`;
  }
  if (event.step === "qa_dataset" && event.pairs !== undefined) {
    return `${event.pairs} Q&A`;
  }
  return "";
}

interface IngestStepperProps {
  /** Progress events received so far, in arrival order. */
  events: IngestProgressEvent[];
}

/**
 * IngestStepper (STORY-040). Renders the ingestion pipeline live: every stage
 * the upload passes through, with a spinner on the active stage, a check on
 * completed stages and the stage's concrete numbers (pages, sections, chunks,
 * Q&A pairs). Purely presentational - the stream drives everything.
 *
 * @param events - Progress events received so far.
 */
export function IngestStepper({ events }: IngestStepperProps): JSX.Element {
  const latest = new Map<string, IngestProgressEvent>();
  for (const event of events) {
    latest.set(event.step, event);
  }
  const order = STEPS.map((step) => step.key);
  const lastSeenIndex = Math.max(
    -1,
    ...order.map((key, index) => (latest.has(key) ? index : -1)),
  );

  return (
    <ol
      aria-label="Ingestion pipeline progress"
      className="mt-md flex w-full list-none flex-col gap-xs rounded-md border border-border-subtle bg-surface p-md text-left"
    >
      {STEPS.map((step, index) => {
        const event = latest.get(step.key);
        const state =
          event === undefined
            ? index <= lastSeenIndex
              ? "active"
              : "pending"
            : index < lastSeenIndex
              ? "done"
              : "done-active-tail";
        const isDone = state === "done" || state === "done-active-tail";
        const isActive = state === "active" || state === "done-active-tail";
        return (
          <li key={step.key} className="flex items-center gap-sm text-body-sm">
            <span
              aria-hidden="true"
              className={
                "flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-caption font-bold " +
                (isDone
                  ? "bg-success text-text-on-primary"
                  : isActive
                    ? "bg-gradient-brand text-text-on-primary animate-pulse"
                    : "bg-surface-sunken text-text-secondary")
              }
            >
              {isDone ? "✓" : index + 1}
            </span>
            <span
              className={
                isActive
                  ? "font-semibold text-text-primary"
                  : isDone
                    ? "text-text-secondary"
                    : "text-text-secondary/70"
              }
            >
              {step.label}
            </span>
            {event !== undefined ? (
              <span className="text-caption text-text-secondary">{detailFor(event)}</span>
            ) : null}
            <span role="status" className="sr-only">
              {isActive ? `${step.label} in progress` : isDone ? `${step.label} done` : ""}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
