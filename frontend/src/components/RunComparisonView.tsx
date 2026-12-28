import { useMemo } from "react";
import { Link } from "react-router-dom";

import type { RunDetailResponse } from "../api/client";
import { formatDurationCompact } from "../research/auditMetrics";
import { CANONICAL_ART50_NOTICE } from "../research/citations";
import { getSourceLabel } from "../research/researchStreamState";
import {
  compareRuns,
  formatRunTimestamp,
  formatSignedDurationMs,
  formatSignedInteger,
  formatUsd,
} from "../research/runComparison";

interface RunComparisonViewProps {
  leftRun: RunDetailResponse;
  rightRun: RunDetailResponse;
  onSwap?: () => void;
}

function deltaToneClass(delta: number, lowerIsBetter = false): string {
  if (delta === 0) {
    return "bg-slate-100 text-slate-600";
  }
  const improved = lowerIsBetter ? delta < 0 : delta > 0;
  return improved ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800";
}

function RunHeaderCard({ label, run }: { label: string; run: RunDetailResponse }) {
  return (
    <div
      data-testid={`compare-card-${label.toLowerCase()}`}
      className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="rounded-full bg-indigo-600 px-2.5 py-0.5 text-xs font-bold text-white">
            Run {label}
          </span>
          <span className="font-mono text-xs text-slate-600">{run.run_id}</span>
          <span
            className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
              run.status === "ok"
                ? "bg-emerald-100 text-emerald-800"
                : "bg-amber-100 text-amber-800"
            }`}
          >
            {run.status}
          </span>
          <span className="rounded-full bg-slate-100 px-2 py-0.5 text-xs font-medium text-slate-700">
            {run.depth} · {run.rounds_executed}r
          </span>
        </div>
        <Link
          to={`/runs/${encodeURIComponent(run.run_id)}`}
          className="text-xs font-semibold text-indigo-700 hover:text-indigo-500"
        >
          Open detail
        </Link>
      </div>

      <p className="mt-2.5 text-sm font-semibold text-slate-900">{run.query}</p>

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500">
        <span>Tenant: {run.tenant_id ?? "unscoped"}</span>
        <span>·</span>
        <span>{formatRunTimestamp(run.created_at)}</span>
        <span>·</span>
        <span>
          {run.citation_validation.is_valid
            ? `Citations verified (${run.citation_validation.valid_cited_ids?.length ?? 0})`
            : `${run.citation_validation.issues?.length ?? 0} citation issues`}
        </span>
      </div>
    </div>
  );
}

export function RunComparisonView({ leftRun, rightRun, onSwap }: RunComparisonViewProps) {
  const diff = useMemo(() => compareRuns(leftRun, rightRun), [leftRun, rightRun]);

  const metricRows: ReadonlyArray<{
    label: string;
    leftValue: string;
    rightValue: string;
    deltaLabel: string;
    deltaClass: string;
  }> = [
    {
      label: "Total tokens",
      leftValue: leftRun.total_tokens.toLocaleString(),
      rightValue: rightRun.total_tokens.toLocaleString(),
      deltaLabel: formatSignedInteger(diff.tokenDelta, "tok"),
      deltaClass: deltaToneClass(diff.tokenDelta, true),
    },
    {
      label: "Duration",
      leftValue: formatDurationCompact(leftRun.total_duration_ms),
      rightValue: formatDurationCompact(rightRun.total_duration_ms),
      deltaLabel: formatSignedDurationMs(diff.durationDeltaMs),
      deltaClass: deltaToneClass(diff.durationDeltaMs, true),
    },
    {
      label: "Estimated cost",
      leftValue: formatUsd(leftRun.estimated_cost_usd ?? 0),
      rightValue: formatUsd(rightRun.estimated_cost_usd ?? 0),
      deltaLabel: `${diff.costDeltaUsd > 0 ? "+" : ""}${formatUsd(diff.costDeltaUsd)}`,
      deltaClass: deltaToneClass(diff.costDeltaUsd, true),
    },
    {
      label: "Graph steps",
      leftValue: String(leftRun.steps_executed),
      rightValue: String(rightRun.steps_executed),
      deltaLabel: formatSignedInteger(diff.stepsDelta),
      deltaClass: deltaToneClass(diff.stepsDelta, true),
    },
    {
      label: "Tool calls",
      leftValue: String(leftRun.tool_calls_executed ?? 0),
      rightValue: String(rightRun.tool_calls_executed ?? 0),
      deltaLabel: formatSignedInteger(diff.toolCallsDelta),
      deltaClass: "bg-slate-100 text-slate-700",
    },
    {
      label: "Research rounds",
      leftValue: `${leftRun.rounds_executed ?? 1} (${leftRun.depth})`,
      rightValue: `${rightRun.rounds_executed ?? 1} (${rightRun.depth})`,
      deltaLabel: formatSignedInteger(diff.roundsDelta),
      deltaClass: "bg-slate-100 text-slate-700",
    },
    {
      label: "Evidence items",
      leftValue: String(leftRun.evidence.length),
      rightValue: String(rightRun.evidence.length),
      deltaLabel: formatSignedInteger(diff.evidenceDelta),
      deltaClass: deltaToneClass(diff.evidenceDelta, false),
    },
  ];

  return (
    <div data-testid="run-comparison-view" className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Run Comparison</h1>
          <p className="mt-1 text-sm text-slate-600">
            Side-by-side comparison of metrics, tools, evidence provenance, and grounded outputs.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onSwap && (
            <button
              type="button"
              onClick={onSwap}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              Swap A / B
            </button>
          )}
          <Link
            to="/runs"
            className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
          >
            Back to runs
          </Link>
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        <RunHeaderCard label="A" run={leftRun} />
        <RunHeaderCard label="B" run={rightRun} />
      </div>

      <section
        aria-label="Metric comparison"
        className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm"
      >
        <div className="border-b border-slate-100 px-6 py-4">
          <h2 className="text-base font-semibold text-slate-900">Performance &amp; Quality Diff</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Delta reflects Run B relative to Run A (B - A).
          </p>
        </div>
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
              <tr>
                <th scope="col" className="px-6 py-3">
                  Metric
                </th>
                <th scope="col" className="px-6 py-3">
                  Run A ({leftRun.run_id})
                </th>
                <th scope="col" className="px-6 py-3">
                  Run B ({rightRun.run_id})
                </th>
                <th scope="col" className="px-6 py-3">
                  Delta (B - A)
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {metricRows.map((row) => (
                <tr key={row.label} className="hover:bg-slate-50/70">
                  <th scope="row" className="px-6 py-3 font-medium text-slate-800">
                    {row.label}
                  </th>
                  <td className="px-6 py-3 font-mono text-xs text-slate-700">{row.leftValue}</td>
                  <td className="px-6 py-3 font-mono text-xs text-slate-700">{row.rightValue}</td>
                  <td className="px-6 py-3">
                    <span
                      className={`inline-flex rounded-full px-2.5 py-0.5 font-mono text-xs font-semibold ${row.deltaClass}`}
                    >
                      {row.deltaLabel}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section
        aria-label="Tools and evidence overlap"
        className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <h2 className="text-base font-semibold text-slate-900">Tools &amp; Evidence Overlap</h2>
        <div className="mt-4 grid gap-4 md:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Shared tools ({diff.sharedTools.length})
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {diff.sharedTools.length > 0 ? (
                diff.sharedTools.map((tool) => (
                  <span
                    key={tool}
                    className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-medium text-emerald-800"
                  >
                    {getSourceLabel(tool)}
                  </span>
                ))
              ) : (
                <span className="text-xs text-slate-500">None</span>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Only in Run A ({diff.onlyLeftTools.length})
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {diff.onlyLeftTools.length > 0 ? (
                diff.onlyLeftTools.map((tool) => (
                  <span
                    key={tool}
                    className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-medium text-indigo-800"
                  >
                    {getSourceLabel(tool)}
                  </span>
                ))
              ) : (
                <span className="text-xs text-slate-500">None</span>
              )}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Only in Run B ({diff.onlyRightTools.length})
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              {diff.onlyRightTools.length > 0 ? (
                diff.onlyRightTools.map((tool) => (
                  <span
                    key={tool}
                    className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-medium text-amber-800"
                  >
                    {getSourceLabel(tool)}
                  </span>
                ))
              ) : (
                <span className="text-xs text-slate-500">None</span>
              )}
            </div>
          </div>
        </div>

        <p className="mt-4 text-xs text-slate-600">
          Evidence origins: <span className="font-semibold">{diff.sharedOrigins.length}</span>{" "}
          shared, <span className="font-semibold">{diff.onlyLeftOrigins.length}</span> unique to Run
          A, <span className="font-semibold">{diff.onlyRightOrigins.length}</span> unique to Run B.
        </p>
      </section>

      <section aria-label="Side-by-side report comparison" className="grid gap-4 md:grid-cols-2">
        {[
          { label: "A", run: leftRun },
          { label: "B", run: rightRun },
        ].map(({ label, run }) => (
          <article
            key={label}
            data-testid={`compare-report-${label.toLowerCase()}`}
            className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
          >
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h2 className="text-base font-semibold text-slate-900">Run {label} Report</h2>
              <span className="font-mono text-xs text-slate-500">{run.run_id}</span>
            </div>

            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Executive Summary
              </h3>
              <p className="mt-1.5 text-sm leading-relaxed text-slate-800">
                {run.report.executive_summary}
              </p>
            </div>

            {run.report.key_findings && run.report.key_findings.length > 0 && (
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Key Findings ({run.report.key_findings.length})
                </h3>
                <ul className="mt-1.5 space-y-1.5 text-sm text-slate-800">
                  {run.report.key_findings.map((finding, index) => (
                    <li
                      key={`${finding.evidence_id}-${index}`}
                      className="rounded-lg bg-slate-50 px-3 py-2"
                    >
                      <span className="mr-1.5 rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-xs font-semibold text-indigo-800">
                        [{finding.evidence_id}]
                      </span>
                      <span>{finding.claim}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Analysis
              </h3>
              <p className="mt-1.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-700">
                {run.report.analysis}
              </p>
            </div>

            {run.report.limitations && run.report.limitations.length > 0 && (
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-amber-700">
                  Limitations ({run.report.limitations.length})
                </h3>
                <ul className="mt-1.5 list-disc space-y-1 pl-5 text-xs text-amber-900">
                  {run.report.limitations.map((item, idx) => (
                    <li key={idx}>{item}</li>
                  ))}
                </ul>
              </div>
            )}

            <p className="border-t border-slate-100 pt-3 text-xs italic text-slate-500">
              {run.report.generated_by_ai_notice || CANONICAL_ART50_NOTICE}
            </p>
          </article>
        ))}
      </section>
    </div>
  );
}
