import { useRef, useState } from "react";
import type { ChangeEvent, DragEvent } from "react";
import type { IngestProgressEvent, IngestRequestFields, ResidencyRegion } from "@/api/types";
import { RESIDENCY_REGIONS } from "@/api/client";
import { IngestStepper } from "@/components/IngestStepper";

interface UploadDropzoneProps {
  uploading?: boolean;
  progressLabel?: string;
  /** Live pipeline events from the streaming ingest (STORY-040). */
  pipelineEvents?: IngestProgressEvent[];
  onUpload: (file: File, fields: IngestRequestFields) => void;
}

/**
 * UploadDropzone (FR-001, FR-027, FR-028). Accepts a PDF or Word document via drag-drop or the
 * native file picker and posts an `IngestRequest` (file + optional title,
 * domain, `no_retention`, `residency_region`, `ocr`) to `POST /v1/documents`.
 *
 * Keyboard-equivalent: the dropzone is a labelled button region; Enter/Space
 * opens the file picker. The progress region is `aria-live="polite"` +
 * `aria-busy` while uploading.
 *
 * @param uploading - Whether an upload is in progress.
 * @param progressLabel - Client-side progress caption (e.g. "Parsing TOC... 40%").
 * @param pipelineEvents - Live pipeline stage events; when present the stepper
 *   renders under the progress bar so the user sees exactly which stage runs.
 * @param onUpload - Called with the selected file and the chosen ingest fields.
 */
export function UploadDropzone({
  uploading = false,
  progressLabel,
  pipelineEvents,
  onUpload,
}: UploadDropzoneProps): JSX.Element {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragOver, setDragOver] = useState<boolean>(false);
  const [noRetention, setNoRetention] = useState<boolean>(false);
  const [residency, setResidency] = useState<ResidencyRegion>("GLOBAL");

  const submitFile = (file: File): void => {
    onUpload(file, { no_retention: noRetention, residency_region: residency });
  };

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>): void => {
    const file = event.target.files?.[0];
    if (file !== undefined) {
      submitFile(file);
    }
  };

  const handleDrop = (event: DragEvent<HTMLDivElement>): void => {
    event.preventDefault();
    setDragOver(false);
    const file = event.dataTransfer.files?.[0];
    if (file !== undefined) {
      submitFile(file);
    }
  };

  const openPicker = (): void => {
    inputRef.current?.click();
  };

  return (
    <div
      className={[
        "rounded-md border-2 border-dashed bg-surface-alt p-lg",
        dragOver ? "border-accent bg-accent-soft" : "border-border-subtle",
      ].join(" ")}
      onDragOver={(event) => {
        event.preventDefault();
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={handleDrop}
    >
      <input
        ref={inputRef}
        type="file"
        accept=".pdf,.docx,.doc,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/msword"
        className="sr-only"
        onChange={handleFileChange}
      />
      <div className="flex flex-col items-center gap-md text-center">
        {/* Drop-zone focal: a paper-page glyph with a marker swipe, not a bare
            icon - it reads as 'your document becomes a study set'. */}
        <span
          aria-hidden="true"
          className="relative flex h-14 w-11 items-end justify-center rounded-md border-2 border-border-subtle bg-surface pb-2 shadow-elevation-1"
        >
          <span className="hl-mark h-1.5 w-6" />
        </span>
        <button
          type="button"
          onClick={openPicker}
          aria-label="Drag a PDF or Word file here, or browse files"
          className="min-h-[44px] rounded-lg bg-gradient-brand px-lg text-body font-semibold text-text-on-primary shadow-elevation-1 transition-[box-shadow,filter] duration-150 ease-standard hover:shadow-elevation-2 hover:brightness-110"
        >
          Drag a PDF or Word file here, or browse files
        </button>
        <p className="text-body-sm text-text-secondary">
          Parsed, routed, embedded and turned into a quiz-ready study set. PDF up
          to 50 MB / 1000 pages. Word (.docx and .doc) supported.
        </p>

        <div className="flex flex-wrap items-center justify-center gap-lg">
          <label className="flex min-h-[44px] items-center gap-sm text-body-sm text-text-primary">
            <input
              type="checkbox"
              checked={noRetention}
              onChange={(event) => setNoRetention(event.target.checked)}
              className="h-4 w-4 accent-accent"
            />
            No-retention mode
          </label>
          <label className="flex min-h-[44px] items-center gap-sm text-body-sm text-text-primary">
            Residency:
            <select
              value={residency}
              onChange={(event) => setResidency(event.target.value as ResidencyRegion)}
              className="min-h-[44px] rounded-md border border-border bg-surface px-sm text-body-sm"
            >
              {RESIDENCY_REGIONS.map((region) => (
                <option key={region} value={region}>
                  {region}
                </option>
              ))}
            </select>
          </label>
        </div>

        {uploading ? (
          <div aria-live="polite" aria-busy="true" className="w-full">
            <p className="text-body-sm text-text-secondary">{progressLabel ?? "Uploading..."}</p>
            {pipelineEvents !== undefined && pipelineEvents.length > 0 ? (
              <IngestStepper events={pipelineEvents} />
            ) : (
              <div className="mt-xs h-2 w-full overflow-hidden rounded-full bg-conf-track">
                <div className="h-full w-1/2 animate-pulse bg-primary" />
              </div>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
