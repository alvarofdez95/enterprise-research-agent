import {
  getSourceLabel,
  RESEARCH_PHASES,
  type PhaseStatus,
  type ResearchStreamState,
  type ToolExecutionProgress,
} from "../research/researchStreamState";

interface ResearchStepperProps {
  state: ResearchStreamState;
}

function formatDuration(ms: number | null): string | null {
  if (ms === null || !Number.isFinite(ms)) {
    return null;
  }
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(2)} s`;
}

function phaseBadgeStyles(status: PhaseStatus): {
  card: string;
  circle: string;
  label: string;
  statusText: string;
} {
  switch (status) {
    case "completed":
      return {
        card: "border-emerald-200 bg-emerald-50/50",
        circle: "bg-emerald-600 text-white",
        label: "text-emerald-950",
        statusText: "Done",
      };
    case "running":
      return {
        card: "border-indigo-300 bg-indigo-50/70 ring-1 ring-indigo-200",
        circle: "bg-indigo-600 text-white animate-pulse",
        label: "text-indigo-950",
        statusText: "Running",
      };
    case "warning":
      return {
        card: "border-amber-300 bg-amber-50/70",
        circle: "bg-amber-500 text-white",
        label: "text-amber-950",
        statusText: "Warning",
      };
    case "error":
      return {
        card: "border-rose-300 bg-rose-50/70",
        circle: "bg-rose-600 text-white",
        label: "text-rose-950",
        statusText: "Error",
      };
    case "cancelled":
      return {
        card: "border-amber-200 bg-amber-50/40",
        circle: "bg-amber-500 text-white",
        label: "text-amber-900",
        statusText: "Cancelled",
      };
    case "pending":
      return {
        card: "border-slate-200 bg-slate-50/60",
        circle: "bg-slate-200 text-slate-600",
        label: "text-slate-600",
        statusText: "Pending",
      };
  }
}

function toolStatusPill(tool: ToolExecutionProgress): { className: string; label: string } {
  switch (tool.status) {
    case "running":
      return { className: "bg-indigo-100 text-indigo-800", label: "Running" };
    case "ok":
      return { className: "bg-emerald-100 text-emerald-800", label: "Completed" };
    case "warning":
      return { className: "bg-amber-100 text-amber-800", label: "Warning" };
    case "error":
      return {
        className: "bg-rose-100 text-rose-800",
        label: tool.timedOut ? "Timed out" : "Failed",
      };
  }
}

function buildLiveAnnouncement(state: ResearchStreamState): string {
  if (state.status === "completed") {
    return "Research run completed.";
  }
  if (state.status === "cancelled") {
    return "Research run cancelled.";
  }
  if (state.status === "error") {
    return `Research run failed: ${state.error?.message ?? "Unknown error"}`;
  }
  const activePhase = RESEARCH_PHASES.find((phase) => state.phases[phase.id].status === "running");
  if (activePhase) {
    const detail = state.phases[activePhase.id].detail;
    return detail ? `Phase ${activePhase.label}: ${detail}` : `Running phase ${activePhase.label}.`;
  }
  return "Research stream ready.";
}

export function ResearchStepper({ state }: ResearchStepperProps) {
  const announcement = buildLiveAnnouncement(state);

  return (
    <section
      aria-label="Live research progress"
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Execution pipeline</h2>
          <p className="text-xs text-slate-500">
            Real-time LangGraph progress across routing, parallel tool calls, fusion, synthesis, and
            citation validation.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {state.depth === "deep" && (
            <span
              data-testid="stepper-round-badge"
              className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-medium text-indigo-800"
            >
              Deep · Round {state.researchRound}
            </span>
          )}
          {state.repaired && (
            <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-medium text-indigo-800">
              Citation repair #{state.repairAttempt}
            </span>
          )}
          {state.runId && (
            <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 font-mono text-xs text-slate-600">
              run: {state.runId}
            </span>
          )}
        </div>
      </div>

      <div role="status" aria-live="polite" className="sr-only">
        {announcement}
      </div>

      <ol
        aria-label="Research pipeline stages"
        className="mt-5 grid grid-cols-1 gap-3 md:grid-cols-5"
      >
        {RESEARCH_PHASES.map((phase, index) => {
          const progress = state.phases[phase.id];
          const styles = phaseBadgeStyles(progress.status);
          const duration = formatDuration(progress.durationMs);

          return (
            <li
              key={phase.id}
              data-testid={`phase-${phase.id}`}
              data-status={progress.status}
              className={`flex flex-col justify-between rounded-xl border p-3.5 transition ${styles.card}`}
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <span
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs font-bold ${styles.circle}`}
                  >
                    {index + 1}
                  </span>
                  <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-600">
                    {styles.statusText}
                  </span>
                </div>
                <p className={`mt-2.5 text-sm font-semibold ${styles.label}`}>{phase.label}</p>
                <p className="mt-0.5 text-xs text-slate-600">
                  {progress.detail ?? phase.description}
                </p>
              </div>
              {duration && <p className="mt-2 font-mono text-[11px] text-slate-500">{duration}</p>}
            </li>
          );
        })}
      </ol>

      {state.plan && (
        <div className="mt-5 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Router plan
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {state.plan.tools.map((tool) => {
                const preferred = state.enabledSources.includes(tool);
                return (
                  <span
                    key={tool}
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      preferred ? "bg-indigo-100 text-indigo-800" : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    {getSourceLabel(tool)}
                  </span>
                );
              })}
            </div>
          </div>
          <p className="mt-2 text-xs text-slate-700">{state.plan.reasoning}</p>
        </div>
      )}

      {state.tools.length > 0 && (
        <div className="mt-4">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
            Parallel tool execution
          </h3>
          <div className="mt-2 grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
            {state.tools.map((tool) => {
              const pill = toolStatusPill(tool);
              const duration = formatDuration(tool.durationMs);
              return (
                <div
                  key={tool.tool}
                  data-testid={`tool-card-${tool.tool}`}
                  data-status={tool.status}
                  className="rounded-xl border border-slate-200 bg-white p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-xs font-semibold text-slate-900">
                      {getSourceLabel(tool.tool)}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${pill.className}`}
                    >
                      {pill.label}
                    </span>
                  </div>
                  {tool.subQuery && (
                    <p className="mt-1.5 line-clamp-2 text-[11px] text-slate-500">
                      {tool.subQuery}
                    </p>
                  )}
                  <div className="mt-2 flex items-center justify-between text-[11px] text-slate-600">
                    <span>
                      {tool.status === "running"
                        ? "Querying source..."
                        : tool.error
                          ? tool.error
                          : `${tool.evidenceCount ?? 0} evidence ${
                              tool.evidenceCount === 1 ? "item" : "items"
                            }`}
                    </span>
                    {duration && (
                      <span className="ml-2 shrink-0 font-mono text-slate-500">{duration}</span>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}
