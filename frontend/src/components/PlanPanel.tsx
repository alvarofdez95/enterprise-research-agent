import { useMemo } from "react";

import type { AuditEvent, ResearchPlan } from "../api/client";
import { extractToolAuditSummaries, formatDurationCompact } from "../research/auditMetrics";
import { ALL_RESEARCH_SOURCES, getSourceLabel } from "../research/researchStreamState";

interface PlanPanelProps {
  plan: ResearchPlan;
  auditTrail: AuditEvent[];
}

export function PlanPanel({ plan, auditTrail }: PlanPanelProps) {
  const toolSummaries = useMemo(() => extractToolAuditSummaries(auditTrail), [auditTrail]);
  const unusedSources = useMemo(
    () => ALL_RESEARCH_SOURCES.filter((source) => !plan.tools.includes(source)),
    [plan.tools],
  );

  return (
    <section
      data-testid="plan-panel"
      aria-label="Research routing plan"
      className="space-y-5 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">Router Plan &amp; Sub-queries</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Structured routing decision produced by the router node before parallel tool fan-out.
          </p>
        </div>
        <span className="rounded-full bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-800">
          {plan.tools.length} {plan.tools.length === 1 ? "source selected" : "sources selected"}
        </span>
      </div>

      <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
        <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Routing reasoning
        </p>
        <p data-testid="plan-reasoning" className="mt-1.5 text-sm leading-relaxed text-slate-800">
          {plan.reasoning}
        </p>
      </div>

      {plan.sub_questions && plan.sub_questions.length > 0 && (
        <div
          data-testid="plan-sub-questions"
          className="rounded-xl border border-indigo-100 bg-indigo-50/50 p-4"
        >
          <p className="text-xs font-semibold uppercase tracking-wide text-indigo-700">
            Decomposed sub-questions ({plan.sub_questions.length})
          </p>
          <ol className="mt-2 list-decimal space-y-1 pl-5 text-sm text-indigo-950">
            {plan.sub_questions.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ol>
        </div>
      )}

      <div>
        <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
          Selected tools &amp; sub-queries
        </h3>

        {plan.tools.length === 0 ? (
          <p className="mt-2 rounded-xl border border-dashed border-slate-200 bg-slate-50 p-4 text-sm text-slate-600">
            The router determined no external tools were required for this query.
          </p>
        ) : (
          <div className="mt-3 grid gap-3 md:grid-cols-2">
            {plan.tools.map((tool) => {
              const subQuery = plan.sub_queries?.[tool];
              const summary = toolSummaries.get(tool);

              return (
                <article
                  key={tool}
                  data-testid={`plan-tool-${tool}`}
                  className="flex flex-col justify-between rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
                >
                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-semibold text-slate-900">
                          {getSourceLabel(tool)}
                        </span>
                        <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600">
                          {tool}
                        </code>
                      </div>
                      {summary && (
                        <span
                          className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                            summary.status === "ok"
                              ? "bg-emerald-100 text-emerald-800"
                              : summary.status === "warning"
                                ? "bg-amber-100 text-amber-800"
                                : "bg-rose-100 text-rose-800"
                          }`}
                        >
                          {summary.status === "ok"
                            ? "Executed"
                            : summary.timedOut
                              ? "Timed out"
                              : "Failed"}
                        </span>
                      )}
                    </div>

                    <div className="mt-3">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Sub-query
                      </p>
                      <p className="mt-1 rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-800">
                        {subQuery && subQuery.trim() ? subQuery : plan.query}
                      </p>
                    </div>
                  </div>

                  {summary && (
                    <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-2.5 text-xs text-slate-600">
                      <span>
                        {summary.error
                          ? summary.error
                          : `${summary.evidenceCount ?? 0} evidence ${
                              summary.evidenceCount === 1 ? "item" : "items"
                            }`}
                      </span>
                      <span className="font-mono text-slate-500">
                        {formatDurationCompact(summary.durationMs)}
                      </span>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        )}
      </div>

      {unusedSources.length > 0 && (
        <div className="border-t border-slate-100 pt-4">
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Not selected for this query
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            {unusedSources.map((source) => (
              <span
                key={source}
                className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs text-slate-500"
              >
                {getSourceLabel(source)}
              </span>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
