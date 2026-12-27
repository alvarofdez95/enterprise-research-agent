import { useEffect } from "react";

import type { Evidence } from "../api/client";
import { isSafeExternalUrl } from "../research/citations";
import { getSourceLabel } from "../research/researchStreamState";
import { TrustBadge } from "./TrustBadge";

interface EvidenceDrawerProps {
  selectedEvidenceId: string | null;
  evidenceList: Evidence[];
  isPinned: boolean;
  onSelectEvidence: (evidenceId: string, pin: boolean) => void;
  onClose: () => void;
}

export function EvidenceDrawer({
  selectedEvidenceId,
  evidenceList,
  isPinned,
  onSelectEvidence,
  onClose,
}: EvidenceDrawerProps) {
  useEffect(() => {
    if (!selectedEvidenceId) {
      return;
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [selectedEvidenceId, onClose]);

  if (!selectedEvidenceId) {
    return null;
  }

  const currentIdx = evidenceList.findIndex((item) => item.evidence_id === selectedEvidenceId);
  const evidence = currentIdx >= 0 ? (evidenceList[currentIdx] ?? null) : null;
  const prevEvidence = currentIdx > 0 ? (evidenceList[currentIdx - 1] ?? null) : null;
  const nextEvidence =
    currentIdx >= 0 && currentIdx < evidenceList.length - 1
      ? (evidenceList[currentIdx + 1] ?? null)
      : null;

  const safeUrl = evidence ? isSafeExternalUrl(evidence.url) : null;
  const hasUnsafeUrl = Boolean(evidence?.url && !safeUrl);
  const metadataEntries = evidence?.metadata ? Object.entries(evidence.metadata) : [];

  return (
    <aside
      aria-label={`Evidence details for ${selectedEvidenceId}`}
      data-testid="evidence-drawer"
      className="flex flex-col rounded-2xl border border-slate-200 bg-slate-50/90 p-5 shadow-sm lg:sticky lg:top-6"
    >
      <div className="flex items-start justify-between gap-3 border-b border-slate-200 pb-3">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-md bg-indigo-600 px-2 py-0.5 font-mono text-xs font-bold text-white">
            [{selectedEvidenceId}]
          </span>
          {evidence && <TrustBadge level={evidence.trust_level} showCode />}
          {isPinned && (
            <span className="rounded-full bg-slate-200 px-2 py-0.5 text-[11px] font-medium text-slate-700">
              Pinned
            </span>
          )}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close evidence panel"
          className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-600 transition hover:bg-slate-100 hover:text-slate-900 focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          Close
        </button>
      </div>

      {!evidence ? (
        <div
          role="alert"
          className="mt-4 rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-900"
        >
          <p className="font-semibold">Unresolved citation [{selectedEvidenceId}]</p>
          <p className="mt-1 text-xs text-rose-800">
            This identifier was cited in the report but does not match any fused evidence item in
            the current run. Review the citation validation issues before relying on this claim.
          </p>
        </div>
      ) : (
        <div className="mt-4 space-y-4">
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-slate-200 bg-white px-2.5 py-0.5 text-xs font-semibold text-slate-700">
                {getSourceLabel(evidence.source_type)}
              </span>
              <span className="font-mono text-[11px] text-slate-500">{evidence.source_type}</span>
            </div>
            <h3 className="mt-2 text-base font-semibold text-slate-900">{evidence.title}</h3>
          </div>

          {evidence.trust_level === "external_untrusted" && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-2.5 text-xs text-rose-900">
              External untrusted source. Content is rendered strictly as plain text and may contain
              unverified or adversarial statements.
            </div>
          )}

          <div>
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Evidence content
            </p>
            <div
              data-testid="evidence-content"
              className="mt-1.5 max-h-72 overflow-y-auto whitespace-pre-wrap break-words rounded-xl border border-slate-200 bg-white p-3.5 text-sm leading-relaxed text-slate-800"
            >
              {evidence.content}
            </div>
          </div>

          <dl className="space-y-2 rounded-xl border border-slate-200 bg-white p-3.5 text-xs">
            <div className="flex flex-col gap-0.5">
              <dt className="font-semibold uppercase tracking-wide text-slate-500">Origin ID</dt>
              <dd className="break-all font-mono text-slate-800">{evidence.origin_id}</dd>
            </div>

            {safeUrl && (
              <div className="flex flex-col gap-0.5">
                <dt className="font-semibold uppercase tracking-wide text-slate-500">Source URL</dt>
                <dd className="break-all">
                  <a
                    href={safeUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="font-medium text-indigo-700 underline decoration-indigo-300 hover:text-indigo-900"
                  >
                    {safeUrl}
                  </a>
                </dd>
              </div>
            )}

            {hasUnsafeUrl && (
              <div className="flex flex-col gap-0.5">
                <dt className="font-semibold uppercase tracking-wide text-slate-500">Source URL</dt>
                <dd className="text-rose-700">Blocked unsafe URL scheme</dd>
              </div>
            )}

            {evidence.tenant_id && (
              <div className="flex items-center justify-between gap-2">
                <dt className="font-semibold uppercase tracking-wide text-slate-500">Tenant</dt>
                <dd className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-slate-700">
                  {evidence.tenant_id}
                </dd>
              </div>
            )}

            {evidence.retrieved_at && (
              <div className="flex items-center justify-between gap-2">
                <dt className="font-semibold uppercase tracking-wide text-slate-500">Retrieved</dt>
                <dd className="font-mono text-slate-600">{evidence.retrieved_at}</dd>
              </div>
            )}

            {metadataEntries.length > 0 && (
              <div className="border-t border-slate-100 pt-2">
                <dt className="font-semibold uppercase tracking-wide text-slate-500">Metadata</dt>
                <dd className="mt-1 space-y-1">
                  {metadataEntries.map(([key, value]) => (
                    <div key={key} className="flex items-baseline justify-between gap-2">
                      <span className="font-mono text-slate-500">{key}</span>
                      <span className="truncate font-mono text-slate-700">
                        {value === null ? "null" : String(value)}
                      </span>
                    </div>
                  ))}
                </dd>
              </div>
            )}
          </dl>
        </div>
      )}

      {evidenceList.length > 1 && (
        <div className="mt-4 flex items-center justify-between border-t border-slate-200 pt-3">
          <button
            type="button"
            disabled={!prevEvidence}
            onClick={() => {
              if (prevEvidence) {
                onSelectEvidence(prevEvidence.evidence_id, true);
              }
            }}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Previous
          </button>
          <span className="font-mono text-xs text-slate-500">
            {currentIdx >= 0 ? `${currentIdx + 1} / ${evidenceList.length}` : "Unmatched"}
          </span>
          <button
            type="button"
            disabled={!nextEvidence}
            onClick={() => {
              if (nextEvidence) {
                onSelectEvidence(nextEvidence.evidence_id, true);
              }
            }}
            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-40"
          >
            Next
          </button>
        </div>
      )}
    </aside>
  );
}
