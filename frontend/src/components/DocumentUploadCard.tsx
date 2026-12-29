import {
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type FormEvent,
} from "react";

import { ApiClientError, type DocumentIngestionJob } from "../api/client";
import { useAuth } from "../auth/useAuth";
import {
  ALLOWED_DOCUMENT_EXTENSIONS,
  DEFAULT_MAX_UPLOAD_BYTES,
  formatFileSize,
  getIngestionProgressPercent,
  validateDocumentFile,
} from "../research/documents";

interface DocumentUploadCardProps {
  onIngestionCompleted: (job: DocumentIngestionJob) => void;
  pollIntervalMs?: number;
}

interface TrackedUploadJob {
  localId: string;
  jobId: string | null;
  docId: string | null;
  filename: string;
  dataSubjectId: string | null;
  status: DocumentIngestionJob["status"] | "uploading";
  chunksIndexed: number;
  error: string | null;
}

const MAX_POLL_ATTEMPTS = 40;

export function DocumentUploadCard({
  onIngestionCompleted,
  pollIntervalMs = 400,
}: DocumentUploadCardProps) {
  const { apiClient, session } = useAuth();
  const isAdmin = session?.role === "admin";

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [dataSubjectId, setDataSubjectId] = useState("");
  const [docId, setDocId] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [jobs, setJobs] = useState<TrackedUploadJob[]>([]);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const timersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map());
  const mountedRef = useRef(true);
  const onCompletedRef = useRef(onIngestionCompleted);
  onCompletedRef.current = onIngestionCompleted;

  useEffect(() => {
    mountedRef.current = true;
    const timers = timersRef.current;
    return () => {
      mountedRef.current = false;
      for (const timer of timers.values()) {
        clearTimeout(timer);
      }
      timers.clear();
    };
  }, []);

  function selectCandidateFile(file: File | null | undefined) {
    if (!file) {
      return;
    }
    const error = validateDocumentFile(file, DEFAULT_MAX_UPLOAD_BYTES);
    if (error) {
      setValidationError(error);
      setSelectedFile(null);
      return;
    }
    setValidationError(null);
    setSelectedFile(file);
  }

  function handleFileInputChange(event: ChangeEvent<HTMLInputElement>) {
    selectCandidateFile(event.target.files?.[0]);
  }

  function handleDragEnter(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(true);
  }

  function handleDragOver(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    if (!isDragging) {
      setIsDragging(true);
    }
  }

  function handleDragLeave(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    event.stopPropagation();
    setIsDragging(false);
    selectCandidateFile(event.dataTransfer.files?.[0]);
  }

  function scheduleJobPoll(localId: string, jobId: string, attempt: number) {
    if (!mountedRef.current) {
      return;
    }
    if (attempt >= MAX_POLL_ATTEMPTS) {
      setJobs((prev) =>
        prev.map((item) =>
          item.localId === localId
            ? {
                ...item,
                status: "failed",
                error: "Timed out waiting for background ingestion status.",
              }
            : item,
        ),
      );
      return;
    }

    const timer = setTimeout(() => {
      timersRef.current.delete(localId);
      void (async () => {
        try {
          const latest = await apiClient.getDocumentJob(jobId);
          if (!mountedRef.current) {
            return;
          }
          setJobs((prev) =>
            prev.map((item) =>
              item.localId === localId
                ? {
                    ...item,
                    jobId: latest.job_id,
                    docId: latest.doc_id,
                    status: latest.status,
                    chunksIndexed: latest.chunks_indexed,
                    error: latest.error ?? null,
                  }
                : item,
            ),
          );

          if (latest.status === "completed") {
            onCompletedRef.current(latest);
          } else if (latest.status === "pending" || latest.status === "processing") {
            scheduleJobPoll(localId, jobId, attempt + 1);
          }
        } catch (err: unknown) {
          if (!mountedRef.current) {
            return;
          }
          const message =
            err instanceof ApiClientError ? err.message : "Failed to poll ingestion status.";
          setJobs((prev) =>
            prev.map((item) =>
              item.localId === localId ? { ...item, status: "failed", error: message } : item,
            ),
          );
        }
      })();
    }, pollIntervalMs);

    timersRef.current.set(localId, timer);
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selectedFile) {
      setValidationError("Select or drop a .md, .txt, or .pdf document first.");
      return;
    }

    const fileError = validateDocumentFile(selectedFile, DEFAULT_MAX_UPLOAD_BYTES);
    if (fileError) {
      setValidationError(fileError);
      return;
    }

    setValidationError(null);
    setIsUploading(true);

    const localId = `upload-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const activeFile = selectedFile;
    const trimmedSubject = dataSubjectId.trim();
    const trimmedTitle = title.trim();
    const trimmedDocId = docId.trim();
    const trimmedTenant = isAdmin ? tenantId.trim() : "";

    setJobs((prev) => [
      {
        localId,
        jobId: null,
        docId: trimmedDocId || null,
        filename: activeFile.name,
        dataSubjectId: trimmedSubject || null,
        status: "uploading",
        chunksIndexed: 0,
        error: null,
      },
      ...prev.slice(0, 7),
    ]);

    try {
      const createdJob = await apiClient.uploadDocument({
        file: activeFile,
        ...(trimmedSubject ? { dataSubjectId: trimmedSubject } : {}),
        ...(trimmedTitle ? { title: trimmedTitle } : {}),
        ...(trimmedDocId ? { docId: trimmedDocId } : {}),
        ...(trimmedTenant ? { tenantId: trimmedTenant } : {}),
      });

      if (!mountedRef.current) {
        return;
      }

      setJobs((prev) =>
        prev.map((item) =>
          item.localId === localId
            ? {
                ...item,
                jobId: createdJob.job_id,
                docId: createdJob.doc_id,
                filename: createdJob.filename,
                dataSubjectId: createdJob.data_subject_id ?? item.dataSubjectId,
                status: createdJob.status,
                chunksIndexed: createdJob.chunks_indexed,
                error: createdJob.error ?? null,
              }
            : item,
        ),
      );

      setSelectedFile(null);
      setTitle("");
      setDataSubjectId("");
      setDocId("");
      setTenantId("");
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }

      if (createdJob.status === "completed") {
        onCompletedRef.current(createdJob);
      } else if (createdJob.status === "pending" || createdJob.status === "processing") {
        scheduleJobPoll(localId, createdJob.job_id, 0);
      }
    } catch (err: unknown) {
      if (!mountedRef.current) {
        return;
      }
      const message =
        err instanceof ApiClientError
          ? `${err.message}${err.runId ? ` (ref: ${err.runId})` : ""}`
          : "Document upload failed.";
      setJobs((prev) =>
        prev.map((item) =>
          item.localId === localId ? { ...item, status: "failed", error: message } : item,
        ),
      );
    } finally {
      if (mountedRef.current) {
        setIsUploading(false);
      }
    }
  }

  return (
    <section
      aria-label="Upload RAG document"
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Upload Document to RAG</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Drag &amp; drop a Markdown, plain text, or PDF document (max{" "}
            {formatFileSize(DEFAULT_MAX_UPLOAD_BYTES)}). Tenant isolation is enforced server-side.
          </p>
        </div>
        <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-xs text-slate-600">
          {ALLOWED_DOCUMENT_EXTENSIONS.join(" · ")}
        </span>
      </div>

      <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-4" noValidate>
        <div
          data-testid="document-dropzone"
          onDragEnter={handleDragEnter}
          onDragOver={handleDragOver}
          onDragLeave={handleDragLeave}
          onDrop={handleDrop}
          className={`flex flex-col items-center justify-center rounded-2xl border-2 border-dashed px-6 py-7 text-center transition ${
            isDragging
              ? "border-indigo-500 bg-indigo-50/70"
              : selectedFile
                ? "border-emerald-300 bg-emerald-50/40"
                : "border-slate-300 bg-slate-50/60 hover:border-indigo-400"
          }`}
        >
          <input
            ref={fileInputRef}
            id="document-file-input"
            type="file"
            accept=".md,.txt,.pdf,text/markdown,text/plain,application/pdf"
            onChange={handleFileInputChange}
            disabled={isUploading}
            className="sr-only"
          />

          {selectedFile ? (
            <div className="space-y-2">
              <p
                data-testid="selected-file-name"
                className="text-sm font-semibold text-emerald-950"
              >
                {selectedFile.name}
              </p>
              <p className="font-mono text-xs text-emerald-800">
                {formatFileSize(selectedFile.size)}
              </p>
              <div className="flex items-center justify-center gap-2 pt-1">
                <label
                  htmlFor="document-file-input"
                  className="cursor-pointer rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
                >
                  Change file
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedFile(null);
                    setValidationError(null);
                    if (fileInputRef.current) {
                      fileInputRef.current.value = "";
                    }
                  }}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
                >
                  Remove
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-2">
              <p className="text-sm font-medium text-slate-800">
                {isDragging
                  ? "Drop your document here"
                  : "Drag and drop a file here, or browse from disk"}
              </p>
              <p className="text-xs text-slate-500">
                Supports .md, .txt, and .pdf files ingested asynchronously into the hybrid vector
                store.
              </p>
              <div className="pt-1">
                <label
                  htmlFor="document-file-input"
                  className="inline-block cursor-pointer rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100"
                >
                  Select file
                </label>
              </div>
            </div>
          )}
        </div>

        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <label
              htmlFor="doc-title-input"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Title (optional)
            </label>
            <input
              id="doc-title-input"
              type="text"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={isUploading}
              placeholder="e.g. Q4 Retention Policy"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          <div>
            <label
              htmlFor="doc-subject-input"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Data Subject ID (GDPR, optional)
            </label>
            <input
              id="doc-subject-input"
              type="text"
              value={dataSubjectId}
              onChange={(e) => setDataSubjectId(e.target.value)}
              disabled={isUploading}
              placeholder="e.g. subject-maria-garcia"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          <div>
            <label
              htmlFor="doc-id-input"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Document ID (optional)
            </label>
            <input
              id="doc-id-input"
              type="text"
              value={docId}
              onChange={(e) => setDocId(e.target.value)}
              disabled={isUploading}
              placeholder="Auto-generated if blank"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          {isAdmin && (
            <div>
              <label
                htmlFor="doc-tenant-input"
                className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
              >
                Tenant override (admin)
              </label>
              <input
                id="doc-tenant-input"
                type="text"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                disabled={isUploading}
                placeholder="Default token tenant"
                className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>
          )}
        </div>

        {validationError && (
          <p
            role="alert"
            data-testid="upload-validation-error"
            className="text-xs font-medium text-rose-600"
          >
            {validationError}
          </p>
        )}

        <div className="flex justify-end">
          <button
            type="submit"
            disabled={isUploading}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {isUploading ? "Uploading..." : "Upload & ingest"}
          </button>
        </div>
      </form>

      {jobs.length > 0 && (
        <div
          data-testid="ingestion-jobs-list"
          aria-live="polite"
          className="mt-5 space-y-2.5 border-t border-slate-100 pt-4"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Ingestion progress
          </p>
          {jobs.map((job) => {
            const percent = getIngestionProgressPercent(job.status);
            const barClass =
              job.status === "completed"
                ? "bg-emerald-500"
                : job.status === "failed"
                  ? "bg-rose-500"
                  : "bg-indigo-600";
            const badgeClass =
              job.status === "completed"
                ? "bg-emerald-100 text-emerald-800"
                : job.status === "failed"
                  ? "bg-rose-100 text-rose-800"
                  : "bg-indigo-100 text-indigo-800";

            return (
              <div
                key={job.localId}
                data-testid={`ingestion-job-${job.jobId ?? job.localId}`}
                data-status={job.status}
                className="rounded-xl border border-slate-200 bg-slate-50/70 p-3"
              >
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-900">{job.filename}</span>
                    {job.docId && (
                      <span className="font-mono text-slate-500">doc: {job.docId}</span>
                    )}
                    {job.dataSubjectId && (
                      <span className="rounded bg-indigo-50 px-1.5 py-0.5 font-mono text-[11px] text-indigo-700">
                        subject: {job.dataSubjectId}
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2">
                    {job.status === "completed" && (
                      <span className="font-mono text-emerald-800">
                        {job.chunksIndexed} {job.chunksIndexed === 1 ? "chunk" : "chunks"} indexed
                      </span>
                    )}
                    <span className={`rounded-full px-2 py-0.5 font-semibold ${badgeClass}`}>
                      {job.status}
                    </span>
                  </div>
                </div>

                <div
                  role="progressbar"
                  aria-label={`Ingestion progress for ${job.filename}`}
                  aria-valuenow={percent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-200"
                >
                  <div
                    className={`h-full rounded-full transition-all duration-300 ${barClass}`}
                    style={{ width: `${percent}%` }}
                  />
                </div>

                {job.error && (
                  <p role="alert" className="mt-1.5 text-xs font-medium text-rose-700">
                    {job.error}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
