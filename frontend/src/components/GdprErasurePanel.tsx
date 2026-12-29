import { useMutation } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";

import { ApiClientError, type GDPRErasureResponse } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { buildErasureReceiptDownload } from "../research/documents";
import { formatRunTimestamp } from "../research/runComparison";
import { triggerBlobDownload } from "../utils/download";

interface GdprErasurePanelProps {
  prefillSubjectId?: string | null;
  onErasureCompleted: (receipt: GDPRErasureResponse) => void;
}

export function GdprErasurePanel({ prefillSubjectId, onErasureCompleted }: GdprErasurePanelProps) {
  const { apiClient, session } = useAuth();
  const isAdmin = session?.role === "admin";

  const [subjectId, setSubjectId] = useState("");
  const [tenantId, setTenantId] = useState("");
  const [confirmStep, setConfirmStep] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [validationError, setValidationError] = useState<string | null>(null);
  const [lastReceipt, setLastReceipt] = useState<GDPRErasureResponse | null>(null);

  useEffect(() => {
    if (prefillSubjectId && prefillSubjectId.trim()) {
      setSubjectId(prefillSubjectId.trim());
      setConfirmStep(false);
      setAcknowledged(false);
      setValidationError(null);
    }
  }, [prefillSubjectId]);

  const erasureMutation = useMutation({
    mutationFn: () => {
      const trimmedSubject = subjectId.trim();
      const trimmedTenant = isAdmin ? tenantId.trim() : "";
      return apiClient.eraseDataSubject({
        data_subject_id: trimmedSubject,
        ...(trimmedTenant ? { tenant_id: trimmedTenant } : {}),
      });
    },
    onSuccess: (receipt) => {
      setLastReceipt(receipt);
      setConfirmStep(false);
      setAcknowledged(false);
      setSubjectId("");
      setTenantId("");
      setValidationError(null);
      onErasureCompleted(receipt);
    },
    onError: (err: unknown) => {
      setConfirmStep(false);
      setAcknowledged(false);
      if (err instanceof ApiClientError) {
        setValidationError(`${err.message}${err.runId ? ` (ref: ${err.runId})` : ""}`);
      } else {
        setValidationError("GDPR Art. 17 erasure request failed.");
      }
    },
  });

  function handleRequestErasure(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = subjectId.trim();
    if (!trimmed) {
      setValidationError("Enter a data_subject_id before requesting erasure.");
      return;
    }
    setValidationError(null);
    setConfirmStep(true);
    setAcknowledged(false);
  }

  function handleDownloadReceipt(receipt: GDPRErasureResponse) {
    const { blob, filename } = buildErasureReceiptDownload(receipt);
    triggerBlobDownload(blob, filename);
  }

  const deletedChunksCount = lastReceipt?.deleted_chunk_ids?.length ?? 0;
  const deletedRunsCount = lastReceipt?.deleted_run_ids?.length ?? 0;

  return (
    <section
      data-testid="gdpr-erasure-panel"
      aria-label="GDPR Art. 17 data subject erasure"
      className="rounded-2xl border border-rose-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">GDPR Art. 17 Right to Erasure</h2>
          <p className="mt-0.5 text-xs text-slate-600">
            Permanently erases all indexed RAG chunks (with index compaction) and persisted run
            history tied to a <code className="font-mono">data_subject_id</code>, then returns a
            verifiable <code className="font-mono">ErasureRecord</code> receipt.
          </p>
        </div>
        <span className="rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-semibold text-rose-800">
          Art. 17 · Irreversible
        </span>
      </div>

      <form onSubmit={handleRequestErasure} className="mt-4 space-y-4" noValidate>
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <label
              htmlFor="gdpr-subject-id"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Data Subject ID
            </label>
            <input
              id="gdpr-subject-id"
              type="text"
              value={subjectId}
              onChange={(e) => {
                setSubjectId(e.target.value);
                setConfirmStep(false);
                setAcknowledged(false);
                if (validationError) {
                  setValidationError(null);
                }
              }}
              disabled={erasureMutation.isPending}
              placeholder="e.g. subject-maria-garcia"
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-rose-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-rose-500/20"
            />
          </div>

          {isAdmin && (
            <div>
              <label
                htmlFor="gdpr-tenant-id"
                className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
              >
                Tenant scope (admin, optional)
              </label>
              <input
                id="gdpr-tenant-id"
                type="text"
                value={tenantId}
                onChange={(e) => {
                  setTenantId(e.target.value);
                  setConfirmStep(false);
                }}
                disabled={erasureMutation.isPending}
                placeholder="Leave blank for all/default scope"
                className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-rose-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-rose-500/20"
              />
            </div>
          )}
        </div>

        {validationError && (
          <p
            role="alert"
            data-testid="gdpr-erasure-error"
            className="text-xs font-medium text-rose-700"
          >
            {validationError}
          </p>
        )}

        {!confirmStep ? (
          <div className="flex justify-end">
            <button
              type="submit"
              disabled={erasureMutation.isPending}
              className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-2 text-sm font-semibold text-rose-800 transition hover:bg-rose-100 focus:outline-none focus:ring-2 focus:ring-rose-500"
            >
              Request Art. 17 erasure
            </button>
          </div>
        ) : (
          <div
            data-testid="gdpr-confirm-box"
            className="space-y-3 rounded-xl border border-rose-300 bg-rose-50/80 p-4"
          >
            <p className="text-sm font-semibold text-rose-950">
              Confirm permanent erasure for{" "}
              <code className="rounded bg-white px-1.5 py-0.5 font-mono text-xs text-rose-900">
                {subjectId.trim()}
              </code>
            </p>
            <p className="text-xs text-rose-900">
              This action removes matching vector chunks, compacts the retrieval index, and deletes
              persisted research runs referencing this data subject within{" "}
              <span className="font-semibold">
                {isAdmin && tenantId.trim()
                  ? tenantId.trim()
                  : (session?.tenantId ?? "your authorized tenant")}
              </span>
              .
            </p>

            <label className="flex items-start gap-2 text-xs font-medium text-rose-950">
              <input
                type="checkbox"
                checked={acknowledged}
                onChange={(e) => setAcknowledged(e.target.checked)}
                disabled={erasureMutation.isPending}
                className="mt-0.5 h-4 w-4 rounded border-rose-300 text-rose-600 focus:ring-rose-500"
              />
              <span>
                I confirm permanent GDPR Art. 17 erasure for {subjectId.trim()} and want to generate
                an auditable ErasureRecord receipt.
              </span>
            </label>

            <div className="flex flex-wrap items-center justify-end gap-2">
              <button
                type="button"
                disabled={erasureMutation.isPending}
                onClick={() => {
                  setConfirmStep(false);
                  setAcknowledged(false);
                }}
                className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!acknowledged || erasureMutation.isPending}
                onClick={() => erasureMutation.mutate()}
                className="rounded-lg bg-rose-600 px-4 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-500 focus:outline-none focus:ring-2 focus:ring-rose-500 disabled:cursor-not-allowed disabled:opacity-50"
              >
                {erasureMutation.isPending ? "Erasing..." : "Confirm permanent erasure"}
              </button>
            </div>
          </div>
        )}
      </form>

      {lastReceipt && (
        <div
          role="status"
          data-testid="gdpr-erasure-receipt"
          className="mt-5 rounded-xl border border-emerald-200 bg-emerald-50/70 p-4"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-sm font-semibold text-emerald-950">ErasureRecord Receipt</p>
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                    lastReceipt.verified_absent
                      ? "bg-emerald-200 text-emerald-900"
                      : "bg-amber-200 text-amber-900"
                  }`}
                >
                  {lastReceipt.verified_absent ? "Verified absent" : "Verification warning"}
                </span>
                <span className="rounded-full bg-white px-2 py-0.5 text-xs font-medium text-emerald-900">
                  {lastReceipt.index_compacted ? "Index compacted" : "Not compacted"}
                </span>
              </div>
              <p className="mt-1 text-xs text-emerald-900">
                Subject{" "}
                <code className="font-mono font-semibold">{lastReceipt.data_subject_id}</code>{" "}
                (tenant: <code className="font-mono">{lastReceipt.tenant_id ?? "all"}</code>)
                {lastReceipt.erased_at ? ` · ${formatRunTimestamp(lastReceipt.erased_at)}` : ""}
              </p>
            </div>

            <button
              type="button"
              onClick={() => handleDownloadReceipt(lastReceipt)}
              className="rounded-lg border border-emerald-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-emerald-900 transition hover:bg-emerald-100 focus:outline-none focus:ring-2 focus:ring-emerald-600"
            >
              Download ErasureRecord JSON
            </button>
          </div>

          <div className="mt-3 grid gap-3 sm:grid-cols-3">
            <div className="rounded-lg bg-white/90 px-3 py-2 text-xs">
              <p className="text-slate-500">Vector chunks deleted</p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-slate-900">
                {deletedChunksCount}
              </p>
            </div>
            <div className="rounded-lg bg-white/90 px-3 py-2 text-xs">
              <p className="text-slate-500">Persisted runs deleted</p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-slate-900">
                {deletedRunsCount}
              </p>
            </div>
            <div className="rounded-lg bg-white/90 px-3 py-2 text-xs">
              <p className="text-slate-500">Run history verified absent</p>
              <p className="mt-0.5 font-mono text-sm font-semibold text-slate-900">
                {lastReceipt.runs_verified_absent ? "Yes" : "No"}
              </p>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}
