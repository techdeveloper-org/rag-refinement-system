import { useCallback, useEffect, useState } from "react";
import type { ApiClient } from "@/api/client";
import { ApiError } from "@/api/errors";
import type {
  Document,
  DocumentListResponse,
  IngestProgressEvent,
  IngestRequestFields,
  IngestResponse,
} from "@/api/types";
import { UploadDropzone } from "@/components/UploadDropzone";
import { DocumentLibrary } from "@/components/DocumentLibrary";
import { Toast } from "@/components/Toast";
import type { ToastTone } from "@/components/Toast";
import { LoadingSkeleton } from "@/components/LoadingSkeleton";

interface UploadLibraryScreenProps {
  client: ApiClient;
  onOpenDocument: (doc: Document) => void;
}

interface ToastState {
  tone: ToastTone;
  message: string;
}

/** A file waiting for its document password so the ingest can be retried. */
interface PendingUnlock {
  file: File;
  fields: IngestRequestFields;
}

/**
 * UploadLibrary screen (FR-001, FR-024, FR-025, FR-026, FR-027, FR-028). Hosts
 * the UploadDropzone and the paginated DocumentLibrary. Upload outcomes
 * (indexed / dedup / fallback-only / error) and erasure/export results surface
 * as Toasts driven by real API responses. A deduplicated upload opens the
 * existing document via onOpenDocument so the toast copy matches the behavior.
 *
 * @param client - The typed API client.
 * @param onOpenDocument - Navigate to the document/chat view for a document.
 */
export function UploadLibraryScreen({ client, onOpenDocument }: UploadLibraryScreenProps): JSX.Element {
  const [list, setList] = useState<DocumentListResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [uploading, setUploading] = useState<boolean>(false);
  const [page, setPage] = useState<number>(1);
  const [toast, setToast] = useState<ToastState | null>(null);
  const [pipelineEvents, setPipelineEvents] = useState<IngestProgressEvent[]>([]);
  const [pendingUnlock, setPendingUnlock] = useState<PendingUnlock | null>(null);
  const [unlockPassword, setUnlockPassword] = useState<string>("");

  const loadPage = useCallback(
    async (targetPage: number): Promise<void> => {
      setLoading(true);
      try {
        const response = await client.listDocuments({ page: targetPage });
        setList(response);
      } catch (error) {
        const message = error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Failed to load documents.";
        setToast({ tone: "error", message });
      } finally {
        setLoading(false);
      }
    },
    [client],
  );

  useEffect(() => {
    void loadPage(page);
  }, [loadPage, page]);

  const openExistingDocument = useCallback(
    async (docId: string | undefined): Promise<void> => {
      setToast({ tone: "info", message: "Already in library - opened existing." });
      if (docId === undefined || docId.length === 0) {
        setToast({
          tone: "warning",
          message: "Already in library, but could not open the existing document.",
        });
        return;
      }
      try {
        const existing = await client.getDocument(docId);
        onOpenDocument(existing);
      } catch (error) {
        const detail =
          error instanceof ApiError ? error.problem.detail ?? error.problem.title : null;
        setToast({
          tone: "warning",
          message:
            detail ?? "Already in library, but could not open the existing document.",
        });
      }
    },
    [client, onOpenDocument],
  );

  const handleUpload = useCallback(
    async (file: File, fields: IngestRequestFields): Promise<void> => {
      setUploading(true);
      setPipelineEvents([]);
      try {
        // Stream the ingest so the user watches every pipeline stage live; the
        // buffered endpoint remains the fallback (older server or a mocked
        // client without the streaming method).
        let result: IngestResponse;
        const streamable = client as unknown as Record<string, unknown>;
        if (typeof streamable.ingestDocumentStream === "function") {
          result = await client.ingestDocumentStream(file, fields, (event) => {
            setPipelineEvents((prev) => [...prev, event]);
          });
        } else {
          result = await client.ingestDocument(file, fields);
        }
        if (result.deduplicated) {
          await openExistingDocument(result.doc_id);
          return;
        }
        if (result.ingest_status === "fallback_only") {
          setToast({ tone: "warning", message: "No TOC detected - full-doc mode." });
        } else if (result.ingest_status === "ephemeral") {
          setToast({ tone: "info", message: "Processed in no-retention mode (not stored)." });
        } else {
          const qaCount = result.qa_pairs_generated ?? 0;
          // A successful ingest must never be reported as a failure: the
          // section count is decoration, so a payload without a TOC still
          // reports success (and the library reload below shows the doc).
          const sectionCount = result.toc?.length ?? 0;
          setToast({
            tone: "success",
            message:
              qaCount > 0
                ? `Indexed - ${sectionCount} sections, ${qaCount} Q&A pairs generated.`
                : `Indexed - ${sectionCount} sections found.`,
          });
        }
        await loadPage(page);
      } catch (error) {
        const problem = error instanceof ApiError ? error.problem : null;
        const message = problem?.detail ?? problem?.title ?? "Upload failed.";
        // A password-protected PDF surfaces as a 422 parse-error whose detail
        // explains the pdf_password option. Park the upload and ask for the
        // password inline instead of leaving the user with a dead-end toast.
        const isLocked =
          problem !== null &&
          problem.status === 422 &&
          (message.includes("password-protected") ||
            message.includes("does not decrypt"));
        if (isLocked) {
          setPendingUnlock({ file, fields });
          setUnlockPassword("");
        }
        setToast({ tone: "error", message });
      } finally {
        setUploading(false);
        setPipelineEvents([]);
      }
    },
    [client, loadPage, page, openExistingDocument],
  );

  const handleDelete = useCallback(
    async (doc: Document): Promise<void> => {
      try {
        await client.deleteDocument(doc.doc_id);
        setToast({ tone: "success", message: "Document erased (DPDP)." });
        await loadPage(page);
      } catch (error) {
        const message = error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Erasure failed.";
        setToast({ tone: "error", message });
      }
    },
    [client, loadPage, page],
  );

  const handleExport = useCallback(
    async (doc: Document): Promise<void> => {
      try {
        const data = await client.exportDocumentData(doc.doc_id);
        setToast({
          tone: "success",
          message: `Exported data: ${data.pii_fields.length} PII field(s) inventoried.`,
        });
      } catch (error) {
        const message = error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Export failed.";
        setToast({ tone: "error", message });
      }
    },
    [client],
  );

  /** Retry the parked upload with the entered document password. */
  const handleUnlockRetry = useCallback((): void => {
    if (pendingUnlock === null || unlockPassword.trim() === "") {
      return;
    }
    const { file, fields } = pendingUnlock;
    setPendingUnlock(null);
    setToast(null);
    void handleUpload(file, { ...fields, pdf_password: unlockPassword });
  }, [pendingUnlock, unlockPassword, handleUpload]);

  return (
    <main id="main-content" className="mx-auto flex max-w-5xl flex-col gap-xl px-md py-xl">
      {toast !== null ? (
        <Toast tone={toast.tone} message={toast.message} onDismiss={() => setToast(null)} />
      ) : null}

      {pendingUnlock !== null ? (
        <form
          className="rounded-xl border border-border-default bg-surface-raised p-md shadow-sm"
          onSubmit={(event) => {
            event.preventDefault();
            handleUnlockRetry();
          }}
        >
          <p className="text-body-sm font-medium text-text-primary">
            {pendingUnlock.file.name} is password-protected
          </p>
          <p className="mt-xs text-body-sm text-text-secondary">
            Enter the document password to unlock and ingest it. The password is
            used in memory only and is never stored.
          </p>
          <div className="mt-sm flex gap-sm">
            <input
              type="password"
              value={unlockPassword}
              onChange={(event) => setUnlockPassword(event.target.value)}
              placeholder="Document password"
              aria-label="Document password"
              autoComplete="off"
              className="w-full rounded-lg border border-border-default bg-surface-base px-sm py-xs text-body-sm text-text-primary outline-none focus:border-accent-primary"
            />
            <button
              type="submit"
              disabled={uploading || unlockPassword.trim() === ""}
              className="rounded-lg bg-accent-primary px-md py-xs text-body-sm font-semibold text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Unlock &amp; ingest
            </button>
            <button
              type="button"
              onClick={() => setPendingUnlock(null)}
              className="rounded-lg border border-border-default px-md py-xs text-body-sm font-medium text-text-secondary hover:bg-surface-hover"
            >
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      <div>
        <h1 className="font-display text-heading-2 font-bold tracking-tight text-text-primary">
          Your <span className="hl-mark">document library</span>
        </h1>
        <p className="mt-xs max-w-xl text-body-sm text-text-secondary">
          Drop a PDF or Word document — it is parsed, routed, embedded, and turned
          into a study set of question/answer pairs you can quiz.
        </p>
      </div>

      <UploadDropzone
        uploading={uploading}
        progressLabel="Ingesting..."
        pipelineEvents={pipelineEvents}
        onUpload={(file, fields) => void handleUpload(file, fields)}
      />

      {loading || list === null ? (
        <LoadingSkeleton variant="card-grid" />
      ) : (
        <DocumentLibrary
          list={list}
          onOpen={onOpenDocument}
          onDelete={(doc) => void handleDelete(doc)}
          onExportData={(doc) => void handleExport(doc)}
          onPageChange={setPage}
        />
      )}
    </main>
  );
}
