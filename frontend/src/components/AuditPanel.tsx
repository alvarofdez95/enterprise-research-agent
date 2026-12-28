import { useMemo, useState } from "react";

import type { AuditEvent, ResearchResponse } from "../api/client";
import {
  extractNodeLatencyMetrics,
  extractStageTokenMetrics,
  formatDurationCompact,
  formatNodeDisplayLabel,
} from "../research/auditMetrics";

interface AuditPanelProps {
  result: ResearchResponse;
}

type StatusFilter = "all" | AuditEvent["status"];

function statusBadgeClass(status: AuditEvent["status"]): string {
  switch (status) {
    case "ok":
      return "bg-emerald-100 text-emerald-800";
    case "warning":
      return "bg-amber-100 text-amber-800";
    case "error":
      return "bg-rose-100 text-rose-800";
  }
}

function statusBarClass(status: AuditEvent["status"]): string {
  switch (status) {
    case "ok":
      return "bg-indigo-500";
    case "warning":
      return "bg-amber-500";
    case "error":
      return "bg-rose-500";
  }
}

function formatEventTimestamp(iso: string | undefined): string {
  if (!iso) {
    return "n/a";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toISOString().slice(11, 23) + "Z";
}

export function AuditPanel({ result }: AuditPanelProps) {
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const auditTrail = useMemo(() => result.audit_trail ?? [], [result.audit_trail]);

  const latencyMetrics = useMemo(() => extractNodeLatencyMetrics(auditTrail), [auditTrail]);
  const tokenMetrics = useMemo(() => extractStageTokenMetrics(auditTrail), [auditTrail]);

  const maxLatencyMs = useMemo(
    () => Math.max(1, ...latencyMetrics.map((row) => row.durationMs)),
    [latencyMetrics],
  );
  const totalStageTokens = useMemo(
    () => tokenMetrics.reduce((acc, row) => acc + row.tokens, 0),
    [tokenMetrics],
  );
  const maxStageTokens = useMemo(
    () => Math.max(1, ...tokenMetrics.map((row) => row.tokens)),
    [tokenMetrics],
  );

  const warningOrErrorCount = useMemo(
    () => auditTrail.filter((ev) => ev.status !== "ok").length,
    [auditTrail],
  );

  const filteredEvents = useMemo(
    () =>
      statusFilter === "all" ? auditTrail : auditTrail.filter((ev) => ev.status === statusFilter),
    [auditTrail, statusFilter],
  );

  return (
    <section
      data-testid="audit-panel"
      aria-label="Execution audit trail and metrics"
      className="space-y-6 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Audit Trail &amp; Telemetry</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Immutable per-node execution trace, latency breakdown, and LLM token budget consumption.
          </p>
        </div>
        <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 font-mono text-xs text-slate-600">
          run: {result.run_id}
        </span>
      </div>

      {/* KPI summary */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Total duration
          </p>
          <p className="mt-1 font-mono text-lg font-semibold text-slate-900">
            {formatDurationCompact(result.total_duration_ms)}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Total tokens
          </p>
          <p className="mt-1 font-mono text-lg font-semibold text-slate-900">
            {result.total_tokens.toLocaleString()}
          </p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Audit events
          </p>
          <p className="mt-1 font-mono text-lg font-semibold text-slate-900">{auditTrail.length}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
            Warnings / Errors
          </p>
          <p
            className={`mt-1 font-mono text-lg font-semibold ${
              warningOrErrorCount > 0 ? "text-amber-700" : "text-emerald-700"
            }`}
          >
            {warningOrErrorCount}
          </p>
        </div>
      </div>

      {/* Latency and Token charts */}
      <div className="grid gap-5 lg:grid-cols-2">
        <div
          data-testid="audit-latency-chart"
          className="rounded-xl border border-slate-200 bg-slate-50/50 p-4"
        >
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Latency by node
            </h3>
            <span className="font-mono text-[11px] text-slate-500">
              max {formatDurationCompact(maxLatencyMs)}
            </span>
          </div>

          {latencyMetrics.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">No node timing events recorded.</p>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {latencyMetrics.map((row) => {
                const widthPct = Math.max(4, Math.round((row.durationMs / maxLatencyMs) * 100));
                return (
                  <li key={row.id} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-medium text-slate-800">{row.label}</span>
                      <span className="shrink-0 font-mono text-slate-600">
                        {formatDurationCompact(row.durationMs)}
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                      <div
                        className={`h-full rounded-full transition-all ${statusBarClass(row.status)}`}
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div
          data-testid="audit-tokens-chart"
          className="rounded-xl border border-slate-200 bg-slate-50/50 p-4"
        >
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Tokens by LLM stage
            </h3>
            <span className="font-mono text-[11px] text-slate-500">
              total {(totalStageTokens || result.total_tokens).toLocaleString()} tok
            </span>
          </div>

          {tokenMetrics.length === 0 ? (
            <p className="mt-3 text-xs text-slate-500">
              Per-stage token breakdown unavailable (run total: {result.total_tokens} tokens).
            </p>
          ) : (
            <ul className="mt-3 space-y-2.5">
              {tokenMetrics.map((row) => {
                const widthPct = Math.max(6, Math.round((row.tokens / maxStageTokens) * 100));
                const sharePct =
                  totalStageTokens > 0 ? Math.round((row.tokens / totalStageTokens) * 100) : 0;
                return (
                  <li key={row.id} className="space-y-1">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-medium text-slate-800">
                        {row.label}
                        {row.model && (
                          <span className="ml-1.5 font-mono text-[10px] text-slate-500">
                            ({row.model})
                          </span>
                        )}
                      </span>
                      <span className="shrink-0 font-mono text-slate-600">
                        {row.tokens.toLocaleString()} tok ({sharePct}%)
                      </span>
                    </div>
                    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                      <div
                        className="h-full rounded-full bg-violet-500 transition-all"
                        style={{ width: `${widthPct}%` }}
                      />
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      </div>

      {/* Chronological Audit Trail Timeline */}
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
            Audit timeline ({filteredEvents.length})
          </h3>
          <div role="group" aria-label="Filter audit events by status" className="flex gap-1">
            {(["all", "ok", "warning", "error"] as const).map((option) => {
              const active = statusFilter === option;
              return (
                <button
                  key={option}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setStatusFilter(option)}
                  className={`rounded-lg px-2.5 py-1 text-xs font-medium capitalize transition focus:outline-none focus:ring-2 focus:ring-indigo-500 ${
                    active
                      ? "bg-indigo-600 text-white"
                      : "border border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
                  }`}
                >
                  {option}
                </button>
              );
            })}
          </div>
        </div>

        {filteredEvents.length === 0 ? (
          <p className="mt-3 rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-xs text-slate-500">
            No audit events match the selected filter.
          </p>
        ) : (
          <ol data-testid="audit-timeline" className="mt-3 space-y-2.5">
            {filteredEvents.map((event, idx) => {
              const detailsEntries = event.details ? Object.entries(event.details) : [];
              return (
                <li
                  key={event.event_id ?? `${event.event_type}-${idx}`}
                  data-testid={`audit-event-${event.event_type}`}
                  className="rounded-xl border border-slate-200 bg-white p-3.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[11px] font-semibold uppercase ${statusBadgeClass(event.status)}`}
                      >
                        {event.status}
                      </span>
                      <span className="font-mono text-xs font-semibold text-slate-900">
                        {event.event_type}
                      </span>
                      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">
                        {formatNodeDisplayLabel(event.node)}
                      </span>
                    </div>

                    <div className="flex items-center gap-3 font-mono text-[11px] text-slate-500">
                      <span>{formatDurationCompact(event.duration_ms)}</span>
                      <span>{formatEventTimestamp(event.timestamp)}</span>
                    </div>
                  </div>

                  {detailsEntries.length > 0 && (
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {detailsEntries.map(([key, value]) => (
                        <span
                          key={key}
                          className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-700"
                        >
                          <span className="text-slate-500">{key}:</span>{" "}
                          {value === null ? "null" : String(value)}
                        </span>
                      ))}
                    </div>
                  )}
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </section>
  );
}
