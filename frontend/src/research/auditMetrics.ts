import type { AuditEvent, ToolName } from "../api/client";

export interface NodeLatencyMetric {
  id: string;
  label: string;
  node: string;
  eventType: AuditEvent["event_type"];
  durationMs: number;
  status: AuditEvent["status"];
}

export interface StageTokenMetric {
  id: string;
  label: string;
  node: string;
  tokens: number;
  cumulativeTokens: number;
  provider: string | null;
  model: string | null;
}

export interface ToolAuditSummary {
  tool: ToolName;
  status: AuditEvent["status"];
  durationMs: number;
  evidenceCount: number | null;
  error: string | null;
  timedOut: boolean;
}

export interface GraphNodeRunStats {
  visits: number;
  totalDurationMs: number;
  status: "ok" | "warning" | "error";
}

function readNumericDetail(details: AuditEvent["details"], key: string): number | null {
  if (!details) {
    return null;
  }
  const value = details[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function readStringDetail(details: AuditEvent["details"], key: string): string | null {
  if (!details) {
    return null;
  }
  const value = details[key];
  return typeof value === "string" && value.trim() ? value : null;
}

/**
 * Extracts per-node latency entries from audit_trail, excluding orchestrator-level
 * run_started / run_completed lifecycle wrappers so stage durations remain comparable.
 */
export function extractNodeLatencyMetrics(auditTrail: readonly AuditEvent[]): NodeLatencyMetric[] {
  const rows: NodeLatencyMetric[] = [];
  for (let i = 0; i < auditTrail.length; i += 1) {
    const event = auditTrail[i];
    if (!event) {
      continue;
    }
    if (event.event_type === "run_started" || event.event_type === "run_completed") {
      continue;
    }
    rows.push({
      id: event.event_id ?? `${event.node}-${i}`,
      label: formatNodeDisplayLabel(event.node),
      node: event.node,
      eventType: event.event_type,
      durationMs: Math.max(0, event.duration_ms),
      status: event.status,
    });
  }
  return rows;
}

/**
 * Computes incremental per-stage token consumption across LLM steps in audit_trail.
 * Backend router_planned emits router tokens, while report_synthesized and report_repaired
 * emit cumulative run totals; this converts them to non-overlapping per-stage deltas.
 */
export function extractStageTokenMetrics(auditTrail: readonly AuditEvent[]): StageTokenMetric[] {
  const rows: StageTokenMetric[] = [];
  let previousCumulative = 0;

  for (let i = 0; i < auditTrail.length; i += 1) {
    const event = auditTrail[i];
    if (!event) {
      continue;
    }
    if (
      event.event_type !== "router_planned" &&
      event.event_type !== "deep_round_planned" &&
      event.event_type !== "report_synthesized" &&
      event.event_type !== "report_repaired"
    ) {
      continue;
    }
    const rawTotal = readNumericDetail(event.details, "total_tokens");
    if (rawTotal === null || rawTotal < 0) {
      continue;
    }

    let delta: number;
    let cumulative: number;
    if (event.event_type === "router_planned") {
      delta = rawTotal;
      cumulative = previousCumulative + rawTotal;
    } else if (rawTotal >= previousCumulative) {
      delta = rawTotal - previousCumulative;
      cumulative = rawTotal;
    } else {
      delta = rawTotal;
      cumulative = previousCumulative + rawTotal;
    }
    previousCumulative = cumulative;

    rows.push({
      id: event.event_id ?? `${event.node}-${i}`,
      label: formatNodeDisplayLabel(event.node),
      node: event.node,
      tokens: delta,
      cumulativeTokens: cumulative,
      provider: readStringDetail(event.details, "provider"),
      model: readStringDetail(event.details, "model"),
    });
  }

  return rows;
}

/**
 * Indexes per-tool execution outcomes from audit_trail so the Plan tab can correlate
 * planned sub-queries with actual runtime duration and evidence counts.
 */
export function extractToolAuditSummaries(
  auditTrail: readonly AuditEvent[],
): Map<ToolName, ToolAuditSummary> {
  const map = new Map<ToolName, ToolAuditSummary>();
  for (const event of auditTrail) {
    if (
      event.event_type !== "tool_executed" &&
      event.event_type !== "tool_failed" &&
      event.event_type !== "tool_fallback_triggered"
    ) {
      continue;
    }
    const candidate =
      readStringDetail(event.details, "tool") ??
      readStringDetail(event.details, "fallback_tool") ??
      (event.node.startsWith("execute_tool:")
        ? event.node.slice("execute_tool:".length)
        : event.node.startsWith("fallback_tool:")
          ? event.node.slice("fallback_tool:".length)
          : null);
    if (!candidate) {
      continue;
    }

    map.set(candidate, {
      tool: candidate,
      status: event.status,
      durationMs: Math.max(0, event.duration_ms),
      evidenceCount: readNumericDetail(event.details, "evidence_count"),
      error: readStringDetail(event.details, "error"),
      timedOut: Boolean(event.details?.timed_out),
    });
  }
  return map;
}

function normalizeGraphNodeId(node: string): string {
  if (node.startsWith("execute_tool:")) {
    return "execute_tool";
  }
  if (node.startsWith("fallback_tool:")) {
    return "fallback_tool";
  }
  return node;
}

function mergeStatus(
  current: "ok" | "warning" | "error",
  incoming: AuditEvent["status"],
): "ok" | "warning" | "error" {
  if (current === "error" || incoming === "error") {
    return "error";
  }
  if (current === "warning" || incoming === "warning") {
    return "warning";
  }
  return "ok";
}

/**
 * Aggregates audit_trail events onto LangGraph node IDs so the graph topology diagram
 * highlights visited nodes, call counts, durations, and warning/error states.
 */
export function summarizeGraphExecution(
  auditTrail: readonly AuditEvent[],
): Map<string, GraphNodeRunStats> {
  const stats = new Map<string, GraphNodeRunStats>();
  let sawStart = false;
  let sawComplete = false;

  for (const event of auditTrail) {
    if (event.event_type === "run_started") {
      sawStart = true;
      continue;
    }
    if (event.event_type === "run_completed") {
      sawComplete = true;
      continue;
    }
    const graphNodeId = normalizeGraphNodeId(event.node);
    const prev = stats.get(graphNodeId);
    if (prev) {
      stats.set(graphNodeId, {
        visits: prev.visits + 1,
        totalDurationMs: prev.totalDurationMs + Math.max(0, event.duration_ms),
        status: mergeStatus(prev.status, event.status),
      });
    } else {
      stats.set(graphNodeId, {
        visits: 1,
        totalDurationMs: Math.max(0, event.duration_ms),
        status: event.status,
      });
    }
  }

  if (sawStart) {
    stats.set("__start__", { visits: 1, totalDurationMs: 0, status: "ok" });
  }
  if (sawComplete) {
    stats.set("__end__", { visits: 1, totalDurationMs: 0, status: "ok" });
  }

  return stats;
}

export function formatNodeDisplayLabel(node: string): string {
  if (node === "__start__") return "Start";
  if (node === "__end__") return "End";
  if (node === "router") return "Router";
  if (node === "execute_tool") return "Execute Tool";
  if (node === "fallback_tool") return "Fallback Tool";
  if (node.startsWith("execute_tool:")) {
    const suffix = node.slice("execute_tool:".length);
    return `Tool: ${suffix}`;
  }
  if (node.startsWith("fallback_tool:")) {
    const suffix = node.slice("fallback_tool:".length);
    return `Fallback: ${suffix}`;
  }
  if (node === "fuse_evidence") return "Fuse Evidence";
  if (node === "synthesize") return "Synthesize";
  if (node === "validate_citations") return "Validate Citations";
  if (node === "repair_report") return "Repair Report";
  if (node === "plan_followup") return "Plan Follow-up";
  if (node === "orchestrator") return "Orchestrator";
  return node;
}

export function formatDurationCompact(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) {
    return "0 ms";
  }
  if (ms < 10) {
    return `${ms.toFixed(1)} ms`;
  }
  if (ms < 1000) {
    return `${Math.round(ms)} ms`;
  }
  return `${(ms / 1000).toFixed(2)} s`;
}
