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
          setToast({
            tone: "success",
            message:
              qaCount > 0
                ? `Indexed - ${result.toc.length} sections, ${qaCount} Q&A pairs generated.`
                : `Indexed - ${result.toc.length} sections found.`,
          });
        }
        await loadPage(page);
      } catch (error) {
        const message = error instanceof ApiError ? error.problem.detail ?? error.problem.title : "Upload failed.";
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

  return (
    <main id="main-content" className="mx-auto flex max-w-5xl flex-col gap-xl px-md py-xl">
      {toast !== null ? (
        <Toast tone={toast.tone} message={toast.message} onDismiss={() => setToast(null)} />
      ) : null}

      <div>
        <h1 className="text-heading-2 font-bold tracking-tight text-text-primary">
          Your <span className="brand-gradient-text">document library</span>
        </h1>
        <p className="mt-xs text-body-sm text-text-secondary">
          Drop a PDF — it is parsed, routed, embedded, and turned into a study set of
          question/answer pairs you can quiz.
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
