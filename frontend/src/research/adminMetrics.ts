import type { StoredRunSummary } from "../api/client";

export interface PrometheusToolStats {
  tool: string;
  totalCalls: number;
  okCalls: number;
  warningCalls: number;
  errorCalls: number;
  avgDurationMs: number | null;
}

export interface ParsedPrometheusMetrics {
  totalRuns: number;
  runsByStatus: Record<string, number>;
  avgRunDurationMs: number | null;
  inputTokens: number;
  outputTokens: number;
  totalTokens: number;
  estimatedCostUsd: number;
  citationValidCount: number;
  citationInvalidCount: number;
  citationIssuesByCode: Record<string, number>;
  errorsBySource: Record<string, number>;
  totalErrors: number;
  tools: PrometheusToolStats[];
}

export interface TenantUsageSummary {
  tenantId: string;
  runCount: number;
  okCount: number;
  warningCount: number;
  totalTokens: number;
  avgTokensPerRun: number;
  peakRunTokens: number;
  peakBudgetPercent: number | null;
  avgDurationMs: number;
  totalToolCalls: number;
  validCitationsCount: number;
}

const SAMPLE_LINE_RE =
  /^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[+-]?Inf|NaN)$/;
const LABEL_PAIR_RE = /([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"\\])*)"/g;

function parseLabels(rawLabels: string | undefined): Record<string, string> {
  const labels: Record<string, string> = {};
  if (!rawLabels) {
    return labels;
  }
  LABEL_PAIR_RE.lastIndex = 0;
  let match: RegExpExecArray | null = LABEL_PAIR_RE.exec(rawLabels);
  while (match !== null) {
    const key = match[1];
    const value = match[2];
    if (key !== undefined && value !== undefined) {
      labels[key] = value.replace(/\\"/g, '"').replace(/\\n/g, "\n").replace(/\\\\/g, "\\");
    }
    match = LABEL_PAIR_RE.exec(rawLabels);
  }
  return labels;
}

/**
 * Parses Prometheus text exposition format 0.0.4 emitted by GET /metrics into structured KPIs.
 */
export function parsePrometheusMetrics(exposition: string): ParsedPrometheusMetrics {
  const runsByStatus: Record<string, number> = {};
  let runDurationSum = 0;
  let runDurationCount = 0;
  let inputTokens = 0;
  let outputTokens = 0;
  let estimatedCostUsd = 0;
  let citationValidCount = 0;
  let citationInvalidCount = 0;
  const citationIssuesByCode: Record<string, number> = {};
  const errorsBySource: Record<string, number> = {};

  const toolMap = new Map<
    string,
    {
      okCalls: number;
      warningCalls: number;
      errorCalls: number;
      otherCalls: number;
      durationSumSec: number;
      durationCount: number;
    }
  >();

  function getOrCreateTool(name: string) {
    let entry = toolMap.get(name);
    if (!entry) {
      entry = {
        okCalls: 0,
        warningCalls: 0,
        errorCalls: 0,
        otherCalls: 0,
        durationSumSec: 0,
        durationCount: 0,
      };
      toolMap.set(name, entry);
    }
    return entry;
  }

  for (const rawLine of exposition.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) {
      continue;
    }
    const match = SAMPLE_LINE_RE.exec(line);
    if (!match) {
      continue;
    }
    const metricName = match[1];
    const rawLabels = match[2];
    const rawValue = match[3];
    if (!metricName || !rawValue) {
      continue;
    }
    const value = Number(rawValue);
    if (!Number.isFinite(value)) {
      continue;
    }
    const labels = parseLabels(rawLabels);

    switch (metricName) {
      case "era_research_runs_total": {
        const status = labels.status ?? "unknown";
        runsByStatus[status] = (runsByStatus[status] ?? 0) + value;
        break;
      }
      case "era_research_run_duration_seconds_sum":
        runDurationSum += value;
        break;
      case "era_research_run_duration_seconds_count":
        runDurationCount += value;
        break;
      case "era_tokens_total": {
        if (labels.type === "input") {
          inputTokens += value;
        } else if (labels.type === "output") {
          outputTokens += value;
        }
        break;
      }
      case "era_estimated_cost_usd_total":
        estimatedCostUsd += value;
        break;
      case "era_citation_validations_total": {
        if (labels.valid === "true") {
          citationValidCount += value;
        } else if (labels.valid === "false") {
          citationInvalidCount += value;
        }
        break;
      }
      case "era_citation_issues_total": {
        const code = labels.code ?? "unknown";
        citationIssuesByCode[code] = (citationIssuesByCode[code] ?? 0) + value;
        break;
      }
      case "era_errors_total": {
        const source = labels.source ?? "unknown";
        errorsBySource[source] = (errorsBySource[source] ?? 0) + value;
        break;
      }
      case "era_tool_calls_total": {
        const toolName = labels.tool ?? "unknown";
        const entry = getOrCreateTool(toolName);
        if (labels.status === "ok") {
          entry.okCalls += value;
        } else if (labels.status === "warning") {
          entry.warningCalls += value;
        } else if (labels.status === "error") {
          entry.errorCalls += value;
        } else {
          entry.otherCalls += value;
        }
        break;
      }
      case "era_tool_duration_seconds_sum": {
        const toolName = labels.tool ?? "unknown";
        getOrCreateTool(toolName).durationSumSec += value;
        break;
      }
      case "era_tool_duration_seconds_count": {
        const toolName = labels.tool ?? "unknown";
        getOrCreateTool(toolName).durationCount += value;
        break;
      }
      default:
        break;
    }
  }

  const totalRuns = Object.values(runsByStatus).reduce((acc, n) => acc + n, 0);
  const totalErrors = Object.values(errorsBySource).reduce((acc, n) => acc + n, 0);
  const tools: PrometheusToolStats[] = Array.from(toolMap.entries())
    .map(([tool, entry]) => {
      const totalCalls = entry.okCalls + entry.warningCalls + entry.errorCalls + entry.otherCalls;
      const avgDurationMs =
        entry.durationCount > 0
          ? Number(((entry.durationSumSec / entry.durationCount) * 1000).toFixed(2))
          : null;
      return {
        tool,
        totalCalls,
        okCalls: entry.okCalls,
        warningCalls: entry.warningCalls,
        errorCalls: entry.errorCalls,
        avgDurationMs,
      };
    })
    .sort((a, b) => b.totalCalls - a.totalCalls || a.tool.localeCompare(b.tool));

  return {
    totalRuns,
    runsByStatus,
    avgRunDurationMs:
      runDurationCount > 0 ? Number(((runDurationSum / runDurationCount) * 1000).toFixed(2)) : null,
    inputTokens,
    outputTokens,
    totalTokens: inputTokens + outputTokens,
    estimatedCostUsd: Number(estimatedCostUsd.toFixed(6)),
    citationValidCount,
    citationInvalidCount,
    citationIssuesByCode,
    errorsBySource,
    totalErrors,
    tools,
  };
}

/**
 * Aggregates persisted run history into per-tenant token consumption and budget utilization rows.
 */
export function summarizeTenantBudgetUsage(
  runs: readonly StoredRunSummary[],
  maxTokensBudget: number | null,
): TenantUsageSummary[] {
  const groups = new Map<
    string,
    {
      runCount: number;
      okCount: number;
      warningCount: number;
      totalTokens: number;
      peakRunTokens: number;
      totalDurationMs: number;
      totalToolCalls: number;
      validCitationsCount: number;
    }
  >();

  for (const run of runs) {
    const key = run.tenant_id && run.tenant_id.trim() ? run.tenant_id.trim() : "unscoped";
    const existing = groups.get(key) ?? {
      runCount: 0,
      okCount: 0,
      warningCount: 0,
      totalTokens: 0,
      peakRunTokens: 0,
      totalDurationMs: 0,
      totalToolCalls: 0,
      validCitationsCount: 0,
    };
    existing.runCount += 1;
    if (run.status === "ok") {
      existing.okCount += 1;
    } else {
      existing.warningCount += 1;
    }
    existing.totalTokens += run.total_tokens;
    existing.peakRunTokens = Math.max(existing.peakRunTokens, run.total_tokens);
    existing.totalDurationMs += run.total_duration_ms;
    existing.totalToolCalls += run.tool_calls_executed ?? 0;
    if (run.citations_valid) {
      existing.validCitationsCount += 1;
    }
    groups.set(key, existing);
  }

  return Array.from(groups.entries())
    .map(([tenantId, stats]) => ({
      tenantId,
      runCount: stats.runCount,
      okCount: stats.okCount,
      warningCount: stats.warningCount,
      totalTokens: stats.totalTokens,
      avgTokensPerRun: Math.round(stats.totalTokens / stats.runCount),
      peakRunTokens: stats.peakRunTokens,
      peakBudgetPercent:
        maxTokensBudget && maxTokensBudget > 0
          ? Number(((stats.peakRunTokens / maxTokensBudget) * 100).toFixed(1))
          : null,
      avgDurationMs: Number((stats.totalDurationMs / stats.runCount).toFixed(1)),
      totalToolCalls: stats.totalToolCalls,
      validCitationsCount: stats.validCitationsCount,
    }))
    .sort((a, b) => b.totalTokens - a.totalTokens || a.tenantId.localeCompare(b.tenantId));
}

export function extractCredentialsFlags(
  config: Record<string, unknown>,
): Array<{ name: string; configured: boolean }> {
  const raw = config.credentials_configured;
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    return [];
  }
  return Object.entries(raw as Record<string, unknown>)
    .map(([name, value]) => ({
      name,
      configured: Boolean(value),
    }))
    .sort((a, b) => a.name.localeCompare(b.name));
}

export function readNumericConfig(config: Record<string, unknown>, key: string): number | null {
  const value = config[key];
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function formatConfigValue(value: unknown): string {
  if (value === null || value === undefined) {
    return "unset";
  }
  if (typeof value === "boolean") {
    return value ? "enabled" : "disabled";
  }
  if (typeof value === "number") {
    return value.toLocaleString();
  }
  if (Array.isArray(value)) {
    return value.length === 0 ? "none" : value.map(String).join(", ");
  }
  if (typeof value === "object") {
    return JSON.stringify(value);
  }
  return String(value);
}
