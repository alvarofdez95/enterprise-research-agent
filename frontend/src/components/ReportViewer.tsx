import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { ApiClientError, type ExportFormat, type ResearchResponse } from "../api/client";
import { useAuth } from "../auth/useAuth";
import {
  CANONICAL_ART50_NOTICE,
  extractEvidenceIdFromHref,
  getTrustLevelMeta,
  isSafeExternalUrl,
  linkifyCitationsInMarkdown,
  resolveReportMarkdown,
  type TrustLevel,
} from "../research/citations";
import { triggerBlobDownload } from "../utils/download";
import { EvidenceDrawer } from "./EvidenceDrawer";
import { TrustBadge } from "./TrustBadge";

interface ReportViewerProps {
  result: ResearchResponse;
}

const TRUST_ORDER: readonly TrustLevel[] = [
  "verified_internal",
  "internal_unverified",
  "external_untrusted",
] as const;

export function ReportViewer({ result }: ReportViewerProps) {
  const { apiClient } = useAuth();

  const [selectedEvidenceId, setSelectedEvidenceId] = useState<string | null>(null);
  const [isPinned, setIsPinned] = useState(false);
  const [copied, setCopied] = useState(false);
  const [exportingFormat, setExportingFormat] = useState<ExportFormat | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const copyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    setSelectedEvidenceId(null);
    setIsPinned(false);
    setActionError(null);
  }, [result.run_id]);

  useEffect(() => {
    return () => {
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
      }
    };
  }, []);

  const evidenceMap = useMemo(
    () => new Map(result.evidence.map((ev) => [ev.evidence_id, ev])),
    [result.evidence],
  );

  const rawMarkdown = useMemo(() => resolveReportMarkdown(result), [result]);
  const linkifiedMarkdown = useMemo(() => linkifyCitationsInMarkdown(rawMarkdown), [rawMarkdown]);

  const trustCounts = useMemo(() => {
    const counts: Record<TrustLevel, number> = {
      verified_internal: 0,
      internal_unverified: 0,
      external_untrusted: 0,
    };
    for (const ev of result.evidence) {
      counts[ev.trust_level] += 1;
    }
    return counts;
  }, [result.evidence]);

  const handleSelectEvidence = useCallback((evidenceId: string, pin: boolean) => {
    setSelectedEvidenceId(evidenceId);
    setIsPinned(pin);
  }, []);

  const handleHoverEvidence = useCallback(
    (evidenceId: string) => {
      if (!isPinned) {
        setSelectedEvidenceId(evidenceId);
      }
    },
    [isPinned],
  );

  const handleCloseDrawer = useCallback(() => {
    setSelectedEvidenceId(null);
    setIsPinned(false);
  }, []);

  async function handleCopyMarkdown() {
    setActionError(null);
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("Clipboard API unavailable");
      }
      await navigator.clipboard.writeText(rawMarkdown);
      setCopied(true);
      if (copyTimerRef.current !== null) {
        clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = setTimeout(() => {
        setCopied(false);
      }, 2000);
    } catch {
      setActionError("Unable to copy Markdown to clipboard in this browser.");
    }
  }

  async function handleExport(format: ExportFormat) {
    setActionError(null);
    setExportingFormat(format);
    try {
      const { blob, filename } = await apiClient.exportRun(result.run_id, format);
      triggerBlobDownload(blob, filename);
    } catch (err: unknown) {
      if (err instanceof ApiClientError) {
        setActionError(err.runId ? `${err.message} (Request ID: ${err.runId})` : err.message);
      } else {
        setActionError(`Failed to download ${format.toUpperCase()} export.`);
      }
    } finally {
      setExportingFormat(null);
    }
  }

  const markdownComponents = useMemo<Components>(
    () => ({
      h1: ({ children }) => (
        <h1 className="text-xl font-bold tracking-tight text-slate-900">{children}</h1>
      ),
      h2: ({ children }) => (
        <h2 className="mt-6 border-b border-slate-100 pb-1.5 text-base font-semibold text-slate-900">
          {children}
        </h2>
      ),
      h3: ({ children }) => (
        <h3 className="mt-4 text-sm font-semibold text-slate-900">{children}</h3>
      ),
      p: ({ children }) => (
        <p className="mt-3 text-sm leading-relaxed text-slate-700">{children}</p>
      ),
      ul: ({ children }) => (
        <ul className="mt-2.5 list-disc space-y-1.5 pl-5 text-sm text-slate-700">{children}</ul>
      ),
      ol: ({ children }) => (
        <ol className="mt-2.5 list-decimal space-y-1.5 pl-5 text-sm text-slate-700">{children}</ol>
      ),
      li: ({ children }) => <li className="leading-relaxed">{children}</li>,
      blockquote: ({ children }) => (
        <blockquote className="mt-3 border-l-4 border-indigo-200 bg-indigo-50/40 px-4 py-2 text-sm text-slate-700">
          {children}
        </blockquote>
      ),
      table: ({ children }) => (
        <div className="mt-3 overflow-x-auto rounded-lg border border-slate-200">
          <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
            {children}
          </table>
        </div>
      ),
      th: ({ children }) => (
        <th className="bg-slate-50 px-3 py-2 font-semibold text-slate-700">{children}</th>
      ),
      td: ({ children }) => <td className="px-3 py-2 text-slate-700">{children}</td>,
      code: ({ children }) => (
        <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-slate-800">
          {children}
        </code>
      ),
      pre: ({ children }) => (
        <pre className="mt-3 overflow-x-auto rounded-xl bg-slate-900 p-3.5 text-xs text-slate-100">
          {children}
        </pre>
      ),
      a: ({ href, children }) => {
        const evidenceId = extractEvidenceIdFromHref(href);
        if (evidenceId) {
          const ev = evidenceMap.get(evidenceId);
          const isSelected = selectedEvidenceId === evidenceId;
          const dotClass = ev ? getTrustLevelMeta(ev.trust_level).dotClass : "bg-rose-500";
          const chipStyle = !ev
            ? "border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100"
            : isSelected
              ? "border-indigo-600 bg-indigo-600 text-white"
              : "border-indigo-200 bg-indigo-50 text-indigo-800 hover:border-indigo-400 hover:bg-indigo-100";

          return (
            <button
              type="button"
              data-testid={`citation-link-${evidenceId}`}
              aria-label={
                ev
                  ? `Inspect evidence ${evidenceId}: ${ev.title}`
                  : `Unresolved evidence ${evidenceId}`
              }
              aria-pressed={isSelected}
              onMouseEnter={() => handleHoverEvidence(evidenceId)}
              onClick={() => handleSelectEvidence(evidenceId, true)}
              className={`mx-0.5 inline-flex items-center gap-1 rounded border px-1.5 py-0.5 align-baseline font-mono text-[11px] font-semibold transition focus:outline-none focus:ring-2 focus:ring-indigo-500 ${chipStyle}`}
            >
              <span
                aria-hidden="true"
                className={`h-1.5 w-1.5 rounded-full ${isSelected ? "bg-white" : dotClass}`}
              />
              <span>[{evidenceId}]</span>
            </button>
          );
        }

        const safeUrl = isSafeExternalUrl(href);
        if (!safeUrl) {
          return <span className="text-slate-700">{children}</span>;
        }
        return (
          <a
            href={safeUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="font-medium text-indigo-700 underline decoration-indigo-300 hover:text-indigo-900"
          >
            {children}
          </a>
        );
      },
    }),
    [evidenceMap, selectedEvidenceId, handleHoverEvidence, handleSelectEvidence],
  );

  const issues = result.citation_validation.issues ?? [];
  const validCitedCount = result.citation_validation.valid_cited_ids?.length ?? 0;
  const art50Notice = result.report.generated_by_ai_notice?.trim() || CANONICAL_ART50_NOTICE;
  const drawerOpen = selectedEvidenceId !== null;

  return (
    <section
      data-testid="research-result-summary"
      aria-label="Verifiable research report"
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      {/* Header, status badges, and copy/export actions */}
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-200 pb-4">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold text-slate-900">Verifiable Research Report</h2>
            <span
              data-testid="citation-validation-badge"
              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                result.citation_validation.is_valid
                  ? "bg-emerald-100 text-emerald-800"
                  : "bg-rose-100 text-rose-800"
              }`}
            >
              {result.citation_validation.is_valid
                ? `Citations verified (${validCitedCount})`
                : `Citation issues (${issues.length})`}
            </span>
          </div>

          <p className="text-xs text-slate-500">
            {result.evidence.length} evidence items · {result.total_tokens} tokens ·{" "}
            {result.steps_executed} steps · {result.tool_calls_executed} tool calls ·{" "}
            {Math.round(result.total_duration_ms)} ms
          </p>

          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            {TRUST_ORDER.filter((level) => trustCounts[level] > 0).map((level) => (
              <span key={level} className="inline-flex items-center gap-1">
                <TrustBadge level={level} />
                <span className="font-mono text-[11px] text-slate-500">x{trustCounts[level]}</span>
              </span>
            ))}
          </div>
        </div>

        <div
          className="flex flex-wrap items-center gap-2"
          role="toolbar"
          aria-label="Report export actions"
        >
          <button
            type="button"
            onClick={() => {
              void handleCopyMarkdown();
            }}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            {copied ? "Copied!" : "Copy Markdown"}
          </button>

          {(["md", "json", "pdf"] as const).map((format) => {
            const busy = exportingFormat === format;
            return (
              <button
                key={format}
                type="button"
                disabled={exportingFormat !== null}
                onClick={() => {
                  void handleExport(format);
                }}
                aria-label={`Download ${format.toUpperCase()}`}
                className="rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold uppercase text-indigo-800 transition hover:bg-indigo-100 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {busy ? `${format.toUpperCase()}...` : `Download ${format.toUpperCase()}`}
              </button>
            );
          })}
        </div>
      </div>

      {actionError && (
        <div
          role="alert"
          data-testid="report-action-error"
          className="mt-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs font-medium text-rose-800"
        >
          {actionError}
        </div>
      )}

      {/* Always-visible EU AI Act Art. 50 transparency disclosure */}
      <div
        data-testid="art50-notice"
        role="note"
        aria-label="EU AI Act Article 50 disclosure"
        className="mt-4 rounded-xl border border-indigo-200 bg-indigo-50/70 px-4 py-3 text-xs font-medium text-indigo-950"
      >
        {art50Notice}
      </div>

      {/* Deterministic citation validation issues panel when is_valid is false */}
      {(!result.citation_validation.is_valid || issues.length > 0) && (
        <div
          data-testid="citation-issues-panel"
          role="region"
          aria-label="Citation validation issues"
          className="mt-4 rounded-xl border border-amber-300 bg-amber-50 p-4 text-xs text-amber-950"
        >
          <p className="font-semibold text-amber-900">
            Citation validation flagged {issues.length} {issues.length === 1 ? "issue" : "issues"}
          </p>
          <ul className="mt-2 space-y-1.5">
            {issues.map((issue, idx) => (
              <li
                key={`${issue.code}-${issue.evidence_id ?? "none"}-${idx}`}
                className="flex flex-wrap items-center gap-2"
              >
                <span className="rounded bg-amber-200/80 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-amber-950">
                  {issue.code}
                </span>
                {issue.evidence_id && (
                  <button
                    type="button"
                    onClick={() => handleSelectEvidence(issue.evidence_id as string, true)}
                    className="rounded border border-amber-400 bg-white px-1.5 py-0.5 font-mono text-[11px] font-semibold text-amber-900 hover:bg-amber-100"
                  >
                    [{issue.evidence_id}]
                  </button>
                )}
                <span>{issue.message}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Sanitized Markdown report + interactive Evidence Side Drawer */}
      <div className={`mt-6 grid gap-6 ${drawerOpen ? "lg:grid-cols-12" : "grid-cols-1"}`}>
        <article
          data-testid="report-markdown-body"
          className={drawerOpen ? "lg:col-span-7" : "w-full"}
        >
          <p className="mb-3 text-xs text-slate-500">
            Hover or click any <span className="font-mono font-semibold text-indigo-700">[E#]</span>{" "}
            citation badge to inspect its source evidence and trust level.
          </p>
          <ReactMarkdown
            remarkPlugins={[remarkGfm]}
            rehypePlugins={[rehypeSanitize]}
            components={markdownComponents}
          >
            {linkifiedMarkdown}
          </ReactMarkdown>

          {result.evidence.length > 0 && (
            <div className="mt-8 border-t border-slate-200 pt-5">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Retrieved evidence sources ({result.evidence.length})
              </h3>
              <div className="mt-3 grid gap-2 sm:grid-cols-2">
                {result.evidence.map((ev) => {
                  const active = selectedEvidenceId === ev.evidence_id;
                  return (
                    <button
                      key={ev.evidence_id}
                      type="button"
                      data-testid={`source-card-${ev.evidence_id}`}
                      onMouseEnter={() => handleHoverEvidence(ev.evidence_id)}
                      onClick={() => handleSelectEvidence(ev.evidence_id, true)}
                      className={`flex flex-col items-start rounded-xl border p-3 text-left transition focus:outline-none focus:ring-2 focus:ring-indigo-500 ${
                        active
                          ? "border-indigo-500 bg-indigo-50/70"
                          : "border-slate-200 bg-slate-50/50 hover:border-slate-300 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex w-full items-center justify-between gap-2">
                        <span className="font-mono text-xs font-bold text-indigo-700">
                          [{ev.evidence_id}]
                        </span>
                        <TrustBadge level={ev.trust_level} />
                      </div>
                      <span className="mt-1.5 line-clamp-1 text-xs font-semibold text-slate-900">
                        {ev.title}
                      </span>
                      <span className="mt-0.5 line-clamp-1 font-mono text-[11px] text-slate-500">
                        {ev.origin_id}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </article>

        {drawerOpen && (
          <div className="lg:col-span-5">
            <EvidenceDrawer
              selectedEvidenceId={selectedEvidenceId}
              evidenceList={result.evidence}
              isPinned={isPinned}
              onSelectEvidence={handleSelectEvidence}
              onClose={handleCloseDrawer}
            />
          </div>
        )}
      </div>
    </section>
  );
}
