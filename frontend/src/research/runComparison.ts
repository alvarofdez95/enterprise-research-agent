import type { RunDetailResponse, ToolName } from "../api/client";

export interface RunComparisonDiff {
  tokenDelta: number;
  durationDeltaMs: number;
  costDeltaUsd: number;
  stepsDelta: number;
  toolCallsDelta: number;
  roundsDelta: number;
  evidenceDelta: number;
  sharedTools: ToolName[];
  onlyLeftTools: ToolName[];
  onlyRightTools: ToolName[];
  sharedOrigins: string[];
  onlyLeftOrigins: string[];
  onlyRightOrigins: string[];
}

/**
 * Computes deterministic metric, tool, and evidence provenance diffs between two persisted runs.
 */
export function compareRuns(left: RunDetailResponse, right: RunDetailResponse): RunComparisonDiff {
  const leftTools = new Set<ToolName>(left.plan.tools);
  const rightTools = new Set<ToolName>(right.plan.tools);

  const sharedTools: ToolName[] = [];
  const onlyLeftTools: ToolName[] = [];
  for (const tool of left.plan.tools) {
    if (rightTools.has(tool)) {
      if (!sharedTools.includes(tool)) {
        sharedTools.push(tool);
      }
    } else if (!onlyLeftTools.includes(tool)) {
      onlyLeftTools.push(tool);
    }
  }
  const onlyRightTools: ToolName[] = [];
  for (const tool of right.plan.tools) {
    if (!leftTools.has(tool) && !onlyRightTools.includes(tool)) {
      onlyRightTools.push(tool);
    }
  }

  const leftOriginList = Array.from(new Set(left.evidence.map((ev) => ev.origin_id)));
  const rightOriginList = Array.from(new Set(right.evidence.map((ev) => ev.origin_id)));
  const leftOrigins = new Set(leftOriginList);
  const rightOrigins = new Set(rightOriginList);

  const sharedOrigins = leftOriginList.filter((origin) => rightOrigins.has(origin));
  const onlyLeftOrigins = leftOriginList.filter((origin) => !rightOrigins.has(origin));
  const onlyRightOrigins = rightOriginList.filter((origin) => !leftOrigins.has(origin));

  return {
    tokenDelta: right.total_tokens - left.total_tokens,
    durationDeltaMs: Number((right.total_duration_ms - left.total_duration_ms).toFixed(2)),
    costDeltaUsd: Number(
      ((right.estimated_cost_usd ?? 0) - (left.estimated_cost_usd ?? 0)).toFixed(6),
    ),
    stepsDelta: right.steps_executed - left.steps_executed,
    toolCallsDelta: (right.tool_calls_executed ?? 0) - (left.tool_calls_executed ?? 0),
    roundsDelta: (right.rounds_executed ?? 1) - (left.rounds_executed ?? 1),
    evidenceDelta: right.evidence.length - left.evidence.length,
    sharedTools,
    onlyLeftTools,
    onlyRightTools,
    sharedOrigins,
    onlyLeftOrigins,
    onlyRightOrigins,
  };
}

export function formatRunTimestamp(iso: string): string {
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

export function formatSignedInteger(delta: number, suffix = ""): string {
  const sign = delta > 0 ? "+" : "";
  const formatted = `${sign}${delta.toLocaleString()}`;
  return suffix ? `${formatted} ${suffix}` : formatted;
}

export function formatSignedDurationMs(deltaMs: number): string {
  const abs = Math.abs(deltaMs);
  const sign = deltaMs > 0 ? "+" : deltaMs < 0 ? "-" : "";
  if (abs < 1000) {
    return `${sign}${Math.round(abs)} ms`;
  }
  return `${sign}${(abs / 1000).toFixed(2)} s`;
}

export function formatUsd(amount: number): string {
  if (!Number.isFinite(amount) || amount === 0) {
    return "$0.0000";
  }
  const abs = Math.abs(amount);
  const sign = amount < 0 ? "-" : "";
  return `${sign}$${abs.toFixed(4)}`;
}
