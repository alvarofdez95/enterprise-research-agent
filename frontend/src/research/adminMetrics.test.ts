import { describe, expect, it } from "vitest";

import type { StoredRunSummary } from "../api/client";
import {
  extractCredentialsFlags,
  formatConfigValue,
  parsePrometheusMetrics,
  summarizeTenantBudgetUsage,
} from "./adminMetrics";

const SAMPLE_PROMETHEUS = `
# HELP era_research_runs_total Total research runs processed by outcome status.
# TYPE era_research_runs_total counter
era_research_runs_total{status="ok"} 5
era_research_runs_total{status="warning"} 1
# HELP era_research_run_duration_seconds End-to-end research run latency in seconds.
# TYPE era_research_run_duration_seconds histogram
era_research_run_duration_seconds_bucket{le="0.25"} 4
era_research_run_duration_seconds_bucket{le="+Inf"} 6
era_research_run_duration_seconds_sum 1.500000
era_research_run_duration_seconds_count 6
# TYPE era_tokens_total counter
era_tokens_total{model="claude-sonnet-4-6",provider="anthropic",type="input"} 4200
era_tokens_total{model="claude-sonnet-4-6",provider="anthropic",type="output"} 1800
# TYPE era_estimated_cost_usd_total counter
era_estimated_cost_usd_total{model="claude-sonnet-4-6",provider="anthropic"} 0.0396
# TYPE era_citation_validations_total counter
era_citation_validations_total{valid="true"} 5
era_citation_validations_total{valid="false"} 1
# TYPE era_citation_issues_total counter
era_citation_issues_total{code="unknown_evidence_id"} 2
# TYPE era_tool_calls_total counter
era_tool_calls_total{status="ok",tool="sql_query"} 4
era_tool_calls_total{status="error",tool="web_search"} 1
era_tool_calls_total{status="ok",tool="web_search"} 2
# TYPE era_tool_duration_seconds histogram
era_tool_duration_seconds_sum{tool="sql_query"} 0.160000
era_tool_duration_seconds_count{tool="sql_query"} 4
era_tool_duration_seconds_sum{tool="web_search"} 0.900000
era_tool_duration_seconds_count{tool="web_search"} 3
# TYPE era_errors_total counter
era_errors_total{source="tool"} 1
era_errors_total{source="budget"} 1
`;

describe("adminMetrics", () => {
  it("parses Prometheus exposition text into structured KPIs and per-tool stats", () => {
    const parsed = parsePrometheusMetrics(SAMPLE_PROMETHEUS);

    expect(parsed.totalRuns).toBe(6);
    expect(parsed.runsByStatus).toEqual({ ok: 5, warning: 1 });
    expect(parsed.avgRunDurationMs).toBe(250);
    expect(parsed.inputTokens).toBe(4200);
    expect(parsed.outputTokens).toBe(1800);
    expect(parsed.totalTokens).toBe(6000);
    expect(parsed.estimatedCostUsd).toBe(0.0396);
    expect(parsed.citationValidCount).toBe(5);
    expect(parsed.citationInvalidCount).toBe(1);
    expect(parsed.citationIssuesByCode).toEqual({ unknown_evidence_id: 2 });
    expect(parsed.totalErrors).toBe(2);
    expect(parsed.errorsBySource).toEqual({ tool: 1, budget: 1 });

    expect(parsed.tools).toEqual([
      {
        tool: "sql_query",
        totalCalls: 4,
        okCalls: 4,
        warningCalls: 0,
        errorCalls: 0,
        avgDurationMs: 40,
      },
      {
        tool: "web_search",
        totalCalls: 3,
        okCalls: 2,
        warningCalls: 0,
        errorCalls: 1,
        avgDurationMs: 300,
      },
    ]);
  });

  it("aggregates per-tenant token consumption and peak budget utilization", () => {
    const runs: StoredRunSummary[] = [
      {
        run_id: "r1",
        tenant_id: "acme",
        query: "Q1",
        status: "ok",
        total_tokens: 4000,
        steps_executed: 4,
        tool_calls_executed: 2,
        total_duration_ms: 200,
        citations_valid: true,
        error_count: 0,
        created_at: "2026-12-29T09:00:00Z",
      },
      {
        run_id: "r2",
        tenant_id: "acme",
        query: "Q2",
        status: "warning",
        total_tokens: 8000,
        steps_executed: 8,
        tool_calls_executed: 4,
        total_duration_ms: 400,
        citations_valid: false,
        error_count: 1,
        created_at: "2026-12-29T09:10:00Z",
      },
      {
        run_id: "r3",
        tenant_id: "beta-corp",
        query: "Q3",
        status: "ok",
        total_tokens: 1600,
        steps_executed: 4,
        tool_calls_executed: 1,
        total_duration_ms: 150,
        citations_valid: true,
        error_count: 0,
        created_at: "2026-12-29T09:20:00Z",
      },
    ];

    const summary = summarizeTenantBudgetUsage(runs, 16000);
    expect(summary).toHaveLength(2);
    expect(summary[0]).toEqual({
      tenantId: "acme",
      runCount: 2,
      okCount: 1,
      warningCount: 1,
      totalTokens: 12000,
      avgTokensPerRun: 6000,
      peakRunTokens: 8000,
      peakBudgetPercent: 50,
      avgDurationMs: 300,
      totalToolCalls: 6,
      validCitationsCount: 1,
    });
    expect(summary[1]?.tenantId).toBe("beta-corp");
    expect(summary[1]?.peakBudgetPercent).toBe(10);
  });

  it("extracts sorted boolean credential flags and formats config values safely", () => {
    const flags = extractCredentialsFlags({
      credentials_configured: {
        openai_api_key: false,
        anthropic_api_key: true,
      },
    });
    expect(flags).toEqual([
      { name: "anthropic_api_key", configured: true },
      { name: "openai_api_key", configured: false },
    ]);

    expect(formatConfigValue(null)).toBe("unset");
    expect(formatConfigValue(true)).toBe("enabled");
    expect(formatConfigValue(false)).toBe("disabled");
    expect(formatConfigValue([])).toBe("none");
    expect(formatConfigValue(["http://localhost:5173"])).toBe("http://localhost:5173");
  });
});
