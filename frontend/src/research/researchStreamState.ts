import type {
  CitationValidationResult,
  ResearchPlan,
  ResearchReport,
  ResearchResponse,
  ToolName,
} from "../api/client";
import type { ResearchStreamEvent } from "../api/stream";

export const MAX_QUERY_LENGTH = 2000;

export type ResearchDepth = "standard" | "deep";

export const ALL_RESEARCH_SOURCES: readonly ToolName[] = [
  "sql_query",
  "rag",
  "web_search",
  "mcp",
  "confluence",
] as const;

export interface SourceOptionMeta {
  id: ToolName;
  label: string;
  shortLabel: string;
  description: string;
}

export const RESEARCH_SOURCE_OPTIONS: readonly SourceOptionMeta[] = [
  {
    id: "sql_query",
    label: "SQL Database",
    shortLabel: "SQL",
    description: "Structured metrics, revenue, and operational tables.",
  },
  {
    id: "rag",
    label: "Internal RAG",
    shortLabel: "RAG",
    description: "Tenant-scoped policies, runbooks, and internal docs.",
  },
  {
    id: "web_search",
    label: "Web Search",
    shortLabel: "Web",
    description: "External market context (untrusted source labeling).",
  },
  {
    id: "mcp",
    label: "MCP Tools",
    shortLabel: "MCP",
    description: "Policy-governed enterprise connectors via MCP.",
  },
  {
    id: "confluence",
    label: "Confluence Wiki",
    shortLabel: "Wiki",
    description: "Policy-governed ADRs, runbooks, and engineering playbooks.",
  },
] as const;

export const SAMPLE_RESEARCH_QUERIES: readonly string[] = [
  "Compare Q4 Enterprise Cloud revenue against our internal data retention SLA policy.",
  "Summarize open customer escalations and relevant compliance requirements for ACME.",
  "What are the current operational KPIs and vendor risk policies for EU AI Act readiness?",
] as const;

export function getSourceLabel(tool: ToolName): string {
  const found = RESEARCH_SOURCE_OPTIONS.find((item) => item.id === tool);
  return found ? found.label : tool;
}

export type ResearchPhaseId = "plan" | "tools" | "fusion" | "synthesis" | "validation";

export type PhaseStatus = "pending" | "running" | "completed" | "warning" | "error" | "cancelled";

export interface PhaseMeta {
  id: ResearchPhaseId;
  label: string;
  description: string;
}

export const RESEARCH_PHASES: readonly PhaseMeta[] = [
  {
    id: "plan",
    label: "Plan",
    description: "Route query and select tools",
  },
  {
    id: "tools",
    label: "Parallel Tools",
    description: "Query sources concurrently",
  },
  {
    id: "fusion",
    label: "Fusion",
    description: "Normalize and deduplicate evidence",
  },
  {
    id: "synthesis",
    label: "Synthesis",
    description: "Draft cited report",
  },
  {
    id: "validation",
    label: "Validation",
    description: "Verify citations and Art. 50 notice",
  },
] as const;

export interface PhaseProgress {
  status: PhaseStatus;
  durationMs: number | null;
  detail: string | null;
}

export interface ToolExecutionProgress {
  tool: ToolName;
  subQuery: string | null;
  status: "running" | "ok" | "warning" | "error";
  evidenceCount: number | null;
  durationMs: number | null;
  error: string | null;
  timedOut: boolean;
}

export type ResearchRunStatus = "idle" | "streaming" | "completed" | "cancelled" | "error";

export interface ResearchErrorInfo {
  code: string;
  message: string;
  runId: string | null;
}

export interface ResearchStreamState {
  status: ResearchRunStatus;
  runId: string | null;
  query: string;
  depth: ResearchDepth;
  researchRound: number;
  enabledSources: ToolName[];
  phases: Record<ResearchPhaseId, PhaseProgress>;
  plan: ResearchPlan | null;
  tools: ToolExecutionProgress[];
  rawEvidenceCount: number | null;
  fusedEvidenceCount: number | null;
  report: ResearchReport | null;
  repaired: boolean;
  repairAttempt: number;
  citationValidation: CitationValidationResult | null;
  result: ResearchResponse | null;
  events: ResearchStreamEvent[];
  error: ResearchErrorInfo | null;
}

function createInitialPhases(): Record<ResearchPhaseId, PhaseProgress> {
  return {
    plan: { status: "pending", durationMs: null, detail: null },
    tools: { status: "pending", durationMs: null, detail: null },
    fusion: { status: "pending", durationMs: null, detail: null },
    synthesis: { status: "pending", durationMs: null, detail: null },
    validation: { status: "pending", durationMs: null, detail: null },
  };
}

export function createInitialResearchStreamState(): ResearchStreamState {
  return {
    status: "idle",
    runId: null,
    query: "",
    depth: "standard",
    researchRound: 1,
    enabledSources: [...ALL_RESEARCH_SOURCES],
    phases: createInitialPhases(),
    plan: null,
    tools: [],
    rawEvidenceCount: null,
    fusedEvidenceCount: null,
    report: null,
    repaired: false,
    repairAttempt: 0,
    citationValidation: null,
    result: null,
    events: [],
    error: null,
  };
}

export type ResearchStreamAction =
  | {
      type: "START_STREAM";
      query: string;
      depth: ResearchDepth;
      enabledSources: ToolName[];
    }
  | {
      type: "STREAM_EVENT";
      event: ResearchStreamEvent;
    }
  | {
      type: "STREAM_CANCELLED";
    }
  | {
      type: "STREAM_ERROR";
      error: ResearchErrorInfo;
    }
  | {
      type: "RESET";
    };

function transitionActivePhases(
  phases: Record<ResearchPhaseId, PhaseProgress>,
  nextStatus: "cancelled" | "error",
): Record<ResearchPhaseId, PhaseProgress> {
  const updated: Record<ResearchPhaseId, PhaseProgress> = { ...phases };
  let marked = false;
  for (const meta of RESEARCH_PHASES) {
    const current = updated[meta.id];
    if (current.status === "running") {
      updated[meta.id] = { ...current, status: nextStatus };
      marked = true;
    }
  }
  if (!marked) {
    for (const meta of RESEARCH_PHASES) {
      if (updated[meta.id].status === "pending") {
        updated[meta.id] = { ...updated[meta.id], status: nextStatus };
        break;
      }
    }
  }
  return updated;
}

function readToolName(event: ResearchStreamEvent): ToolName | null {
  const candidate = event.data?.tool ?? event.details.tool ?? event.details.fallback_tool;
  if (typeof candidate === "string" && candidate.trim()) {
    return candidate.trim();
  }
  if (event.node.startsWith("execute_tool:")) {
    return event.node.slice("execute_tool:".length) || null;
  }
  if (event.node.startsWith("fallback_tool:")) {
    return event.node.slice("fallback_tool:".length) || null;
  }
  return null;
}

function readNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function applyStreamEvent(
  state: ResearchStreamState,
  event: ResearchStreamEvent,
): ResearchStreamState {
  const events = [...state.events, event];
  const runId = event.run_id || state.runId;
  const phases: Record<ResearchPhaseId, PhaseProgress> = { ...state.phases };

  switch (event.event_type) {
    case "run_started": {
      phases.plan = {
        status: "running",
        durationMs: null,
        detail: "Planning source routing",
      };
      return {
        ...state,
        status: "streaming",
        runId,
        phases,
        events,
      };
    }

    case "router_planned": {
      const plan = event.data?.plan ?? null;
      const plannedTools: ToolExecutionProgress[] = plan
        ? plan.tools.map((tool) => ({
            tool,
            subQuery: plan.sub_queries?.[tool] ?? null,
            status: "running",
            evidenceCount: null,
            durationMs: null,
            error: null,
            timedOut: false,
          }))
        : [];

      const count = plannedTools.length;
      phases.plan = {
        status: "completed",
        durationMs: event.duration_ms,
        detail: count === 1 ? "1 source selected" : `${count} sources selected`,
      };

      if (count > 0) {
        phases.tools = {
          status: "running",
          durationMs: null,
          detail: `0 / ${count} completed`,
        };
      } else {
        phases.tools = {
          status: "completed",
          durationMs: 0,
          detail: "No external tools required",
        };
        phases.fusion = {
          status: "running",
          durationMs: null,
          detail: "Preparing evidence",
        };
      }

      return {
        ...state,
        runId,
        plan,
        tools: plannedTools,
        phases,
        events,
      };
    }

    case "deep_round_planned": {
      const roundPlan = event.data?.plan ?? null;
      const mergedPlan = event.data?.merged_plan ?? roundPlan ?? state.plan;
      const nextRound =
        readNumber(event.data?.round) ?? readNumber(event.details.round) ?? state.researchRound + 1;

      const updatedTools = [...state.tools];
      const followupTools = roundPlan?.tools ?? [];
      for (const tool of followupTools) {
        const subQuery = roundPlan?.sub_queries?.[tool] ?? null;
        const existingIdx = updatedTools.findIndex((entry) => entry.tool === tool);
        if (existingIdx >= 0) {
          updatedTools[existingIdx] = {
            tool,
            subQuery,
            status: "running",
            evidenceCount: null,
            durationMs: null,
            error: null,
            timedOut: false,
          };
        } else {
          updatedTools.push({
            tool,
            subQuery,
            status: "running",
            evidenceCount: null,
            durationMs: null,
            error: null,
            timedOut: false,
          });
        }
      }

      phases.plan = {
        status: "completed",
        durationMs: event.duration_ms,
        detail: `Round ${nextRound} follow-up (${followupTools.length} ${
          followupTools.length === 1 ? "source" : "sources"
        })`,
      };
      phases.tools = {
        status: followupTools.length > 0 ? "running" : "completed",
        durationMs: null,
        detail:
          followupTools.length > 0
            ? `Round ${nextRound}: querying ${followupTools.length} ${
                followupTools.length === 1 ? "source" : "sources"
              }`
            : `Round ${nextRound}: no additional tools`,
      };
      phases.fusion = { status: "pending", durationMs: null, detail: null };
      phases.synthesis = { status: "pending", durationMs: null, detail: null };
      phases.validation = { status: "pending", durationMs: null, detail: null };

      return {
        ...state,
        runId,
        researchRound: nextRound,
        plan: mergedPlan,
        tools: updatedTools,
        phases,
        events,
      };
    }

    case "deep_research_stopped": {
      return {
        ...state,
        runId,
        events,
      };
    }

    case "tool_executed":
    case "tool_failed":
    case "tool_fallback_triggered": {
      const toolName = readToolName(event);
      const isFailure = event.event_type === "tool_failed";
      const evidenceCount = isFailure
        ? 0
        : (readNumber(event.data?.evidence_count) ?? readNumber(event.details.evidence_count) ?? 0);
      const rawErr = event.data?.error ?? event.details.error;
      const errorText = isFailure && typeof rawErr === "string" ? rawErr : null;
      const timedOut = Boolean(event.data?.timed_out ?? event.details.timed_out);
      const nextToolStatus: ToolExecutionProgress["status"] = isFailure
        ? event.status === "warning"
          ? "warning"
          : "error"
        : "ok";

      let updatedTools = [...state.tools];
      if (toolName) {
        const existingIdx = updatedTools.findIndex((entry) => entry.tool === toolName);
        if (existingIdx >= 0) {
          const prev = updatedTools[existingIdx];
          if (prev) {
            updatedTools[existingIdx] = {
              ...prev,
              status: nextToolStatus,
              evidenceCount,
              durationMs: event.duration_ms,
              error: errorText,
              timedOut,
            };
          }
        } else {
          updatedTools = [
            ...updatedTools,
            {
              tool: toolName,
              subQuery: null,
              status: nextToolStatus,
              evidenceCount,
              durationMs: event.duration_ms,
              error: errorText,
              timedOut,
            },
          ];
        }
      }

      const completedCount = updatedTools.filter((entry) => entry.status !== "running").length;
      const totalCount = updatedTools.length;
      const failedCount = updatedTools.filter(
        (entry) => entry.status === "error" || entry.status === "warning",
      ).length;
      const maxDuration = updatedTools.reduce(
        (acc, entry) => Math.max(acc, entry.durationMs ?? 0),
        0,
      );

      if (totalCount > 0 && completedCount === totalCount) {
        const allFailed = failedCount === totalCount;
        phases.tools = {
          status: allFailed ? "error" : failedCount > 0 ? "warning" : "completed",
          durationMs: maxDuration,
          detail:
            failedCount > 0
              ? `${completedCount - failedCount} ok, ${failedCount} failed`
              : `${completedCount} / ${totalCount} completed`,
        };
        if (phases.fusion.status === "pending") {
          phases.fusion = {
            status: "running",
            durationMs: null,
            detail: "Fusing evidence",
          };
        }
      } else {
        phases.tools = {
          status: "running",
          durationMs: null,
          detail: `${completedCount} / ${totalCount} completed`,
        };
      }

      return {
        ...state,
        runId,
        tools: updatedTools,
        phases,
        events,
      };
    }

    case "evidence_fused": {
      const fusedList = Array.isArray(event.data?.evidence) ? event.data.evidence : null;
      const fusedCount =
        fusedList?.length ?? readNumber(event.details.fused_count) ?? state.fusedEvidenceCount ?? 0;
      const rawCount = readNumber(event.details.raw_count) ?? fusedCount;

      if (phases.tools.status === "running") {
        phases.tools = {
          ...phases.tools,
          status: "completed",
        };
      }
      phases.fusion = {
        status: "completed",
        durationMs: event.duration_ms,
        detail: `${fusedCount} unique evidence items`,
      };
      phases.synthesis = {
        status: "running",
        durationMs: null,
        detail: "Generating cited report",
      };

      return {
        ...state,
        runId,
        rawEvidenceCount: rawCount,
        fusedEvidenceCount: fusedCount,
        phases,
        events,
      };
    }

    case "report_token": {
      if (phases.synthesis.status === "pending") {
        phases.synthesis = {
          status: "running",
          durationMs: null,
          detail: "Streaming report tokens",
        };
      }
      return {
        ...state,
        runId,
        phases,
        events,
      };
    }

    case "report_ready": {
      const report = event.data?.report ?? state.report;
      const citedCount =
        report?.cited_evidence_ids?.length ?? readNumber(event.details.cited_count) ?? 0;

      phases.synthesis = {
        status: "completed",
        durationMs: event.duration_ms,
        detail: `${citedCount} evidence IDs cited`,
      };
      phases.validation = {
        status: "running",
        durationMs: null,
        detail: "Checking citations and Art. 50 notice",
      };

      return {
        ...state,
        runId,
        report,
        phases,
        events,
      };
    }

    case "report_repaired": {
      const report = event.data?.report ?? state.report;
      const attempt =
        readNumber(event.data?.attempt) ??
        readNumber(event.details.attempt) ??
        state.repairAttempt + 1;
      const citedCount =
        report?.cited_evidence_ids?.length ?? readNumber(event.details.cited_count) ?? 0;

      phases.synthesis = {
        status: "completed",
        durationMs: event.duration_ms,
        detail: `Repaired (attempt ${attempt}) · ${citedCount} cited`,
      };
      phases.validation = {
        status: "running",
        durationMs: null,
        detail: "Re-validating repaired report",
      };

      return {
        ...state,
        runId,
        report,
        repaired: true,
        repairAttempt: attempt,
        phases,
        events,
      };
    }

    case "citations_validated": {
      const validation = event.data?.citation_validation ?? state.citationValidation;
      const isValid =
        validation?.is_valid ??
        (typeof event.details.is_valid === "boolean" ? event.details.is_valid : true);
      const issueCount = validation?.issues?.length ?? readNumber(event.details.issue_count) ?? 0;

      phases.validation = {
        status: isValid ? "completed" : "warning",
        durationMs: event.duration_ms,
        detail: isValid
          ? "All citations verified"
          : `${issueCount} citation ${issueCount === 1 ? "issue" : "issues"} detected`,
      };

      return {
        ...state,
        runId,
        citationValidation: validation,
        phases,
        events,
      };
    }

    case "run_completed": {
      const result = event.data?.result ?? null;
      if (phases.plan.status === "running" || phases.plan.status === "pending") {
        phases.plan = { ...phases.plan, status: "completed" };
      }
      if (phases.tools.status === "running" || phases.tools.status === "pending") {
        phases.tools = { ...phases.tools, status: "completed" };
      }
      if (phases.fusion.status === "running" || phases.fusion.status === "pending") {
        phases.fusion = { ...phases.fusion, status: "completed" };
      }
      if (phases.synthesis.status === "running" || phases.synthesis.status === "pending") {
        phases.synthesis = { ...phases.synthesis, status: "completed" };
      }
      if (phases.validation.status === "running" || phases.validation.status === "pending") {
        const valid = result?.citation_validation.is_valid ?? true;
        phases.validation = {
          ...phases.validation,
          status: valid ? "completed" : "warning",
        };
      }

      return {
        ...state,
        status: "completed",
        runId: result?.run_id ?? runId,
        researchRound: result?.rounds_executed ?? state.researchRound,
        plan: result?.plan ?? state.plan,
        report: result?.report ?? state.report,
        citationValidation: result?.citation_validation ?? state.citationValidation,
        fusedEvidenceCount: result?.evidence.length ?? state.fusedEvidenceCount,
        result,
        phases,
        events,
        error: null,
      };
    }

    case "error": {
      const errObj = event.data?.error;
      const code =
        errObj && typeof errObj === "object" && typeof errObj.code === "string"
          ? errObj.code
          : typeof event.details.code === "string"
            ? event.details.code
            : "stream_error";
      const message =
        errObj && typeof errObj === "object" && typeof errObj.message === "string"
          ? errObj.message
          : typeof event.details.message === "string"
            ? event.details.message
            : "Research execution failed.";
      const errRunId =
        errObj && typeof errObj === "object" && typeof errObj.run_id === "string"
          ? errObj.run_id
          : runId;

      return {
        ...state,
        status: "error",
        runId: errRunId,
        phases: transitionActivePhases(phases, "error"),
        events,
        error: {
          code,
          message,
          runId: errRunId,
        },
      };
    }
  }
}

export function researchStreamReducer(
  state: ResearchStreamState,
  action: ResearchStreamAction,
): ResearchStreamState {
  switch (action.type) {
    case "START_STREAM": {
      const phases = createInitialPhases();
      phases.plan = {
        status: "running",
        durationMs: null,
        detail: "Connecting to research stream",
      };
      return {
        status: "streaming",
        runId: null,
        query: action.query,
        depth: action.depth,
        researchRound: 1,
        enabledSources: [...action.enabledSources],
        phases,
        plan: null,
        tools: [],
        rawEvidenceCount: null,
        fusedEvidenceCount: null,
        report: null,
        repaired: false,
        repairAttempt: 0,
        citationValidation: null,
        result: null,
        events: [],
        error: null,
      };
    }

    case "STREAM_EVENT":
      return applyStreamEvent(state, action.event);

    case "STREAM_CANCELLED":
      return {
        ...state,
        status: "cancelled",
        phases: transitionActivePhases(state.phases, "cancelled"),
        error: null,
      };

    case "STREAM_ERROR":
      return {
        ...state,
        status: "error",
        runId: action.error.runId ?? state.runId,
        phases: transitionActivePhases(state.phases, "error"),
        error: action.error,
      };

    case "RESET":
      return createInitialResearchStreamState();
  }
}
