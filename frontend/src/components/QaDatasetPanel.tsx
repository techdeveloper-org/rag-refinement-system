import { useEffect, useState } from "react";
import type { ApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type { DocumentId, QaDatasetResponse } from "@/api/types";

interface QaDatasetPanelProps {
  client: ApiClient;
  documentId: DocumentId;
}

/**
 * QaDatasetPanel (STORY-039). Shows the document's generated self-study
 * question/answer dataset: the pair count as a headline stat and the pairs
 * themselves in a collapsible, page-ordered list. Empty state explains that
 * the dataset is generated at ingest time (QA_GENERATOR_PROVIDER).
 *
 * @param client - The typed API client.
 * @param documentId - The open document id.
 */
export function QaDatasetPanel({ client, documentId }: QaDatasetPanelProps): JSX.Element {
  const [dataset, setDataset] = useState<QaDatasetResponse | null>(null);
  const [expanded, setExpanded] = useState<boolean>(false);
  const [failed, setFailed] = useState<boolean>(false);

  useEffect(() => {
    let active = true;
    setFailed(false);
    void client
      .getQaDataset(documentId)
      .then((response) => {
        if (active) {
          setDataset(response);
        }
      })
      .catch((caught: unknown) => {
        if (active) {
          setFailed(!(caught instanceof ApiError) || true);
          setDataset(null);
        }
      });
    return () => {
      active = false;
    };
  }, [client, documentId]);

  const total = dataset?.total_count ?? 0;
  const pairs = dataset?.data ?? [];
  const visible = expanded ? pairs : pairs.slice(0, 4);

  return (
    <section
      aria-label="Generated question and answer dataset"
      className="rounded-lg border border-border-subtle bg-surface p-lg shadow-elevation-1"
    >
      <div className="flex items-start justify-between gap-md">
        <div>
          <h2 className="text-heading-3 font-bold text-text-primary">Study set</h2>
          <p className="mt-xs text-body-sm text-text-secondary">
            Auto-generated question/answer pairs from this document, embedded at
            ingest so question-style queries retrieve grounded answers.
          </p>
        </div>
        <span
          aria-label={`${total} question answer pairs`}
          className="shrink-0 rounded-full bg-accent-soft px-md py-xs text-caption font-bold text-accent-deep"
        >
          {failed ? "—" : `${total} Q&A`}
        </span>
      </div>

      {total > 0 ? (
        <>
          <ul className="mt-md flex list-none flex-col gap-sm">
            {visible.map((pair) => (
              <li
                key={pair.qa_id}
                className="rounded-md border border-border-subtle bg-surface-alt p-md"
              >
                <p className="flex items-start gap-sm text-body-sm font-semibold text-text-primary">
                  <span aria-hidden="true" className="text-accent">Q</span>
                  <span>
                    {pair.question}
                    <span className="ml-sm font-normal text-caption text-text-secondary">
                      p.{pair.page}
                    </span>
                  </span>
                </p>
                <p className="mt-xs flex items-start gap-sm text-body-sm text-text-secondary">
                  <span aria-hidden="true" className="font-bold text-teal">A</span>
                  <span>{pair.answer}</span>
                </p>
              </li>
            ))}
          </ul>
          {pairs.length > 4 ? (
            <button
              type="button"
              onClick={() => setExpanded((prev) => !prev)}
              className="mt-md min-h-[44px] rounded-md px-sm text-body-sm font-semibold text-primary hover:bg-accent-soft"
            >
              {expanded ? "Show fewer" : `Show all ${pairs.length} loaded of ${total}`}
            </button>
          ) : null}
        </>
      ) : (
        <p className="mt-md rounded-md border border-dashed border-border-subtle bg-surface-alt px-md py-lg text-body-sm text-text-secondary">
          {failed
            ? "The study set could not be loaded right now."
            : "No study set yet. It is generated automatically when the document is ingested (set QA_GENERATOR_PROVIDER to enable)."}
        </p>
      )}
    </section>
  );
}
