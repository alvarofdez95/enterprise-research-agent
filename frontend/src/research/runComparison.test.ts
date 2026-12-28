import { describe, expect, it } from "vitest";

import type { RunDetailResponse } from "../api/client";
import { CANONICAL_ART50_NOTICE } from "./citations";
import {
  compareRuns,
  formatRunTimestamp,
  formatSignedDurationMs,
  formatSignedInteger,
  formatUsd,
} from "./runComparison";

function makeRun(overrides: Partial<RunDetailResponse> = {}): RunDetailResponse {
  const base: RunDetailResponse = {
    run_id: "run-a",
    trace_id: "trace-a",
    conversation_id: null,
    tenant_id: "acme",
    status: "ok",
    created_at: "2026-12-28T10:00:00Z",
    depth: "standard",
    rounds_executed: 1,
    query: "Compare Q4 revenue with SLA policy",
    plan: {
      query: "Compare Q4 revenue with SLA policy",
      tools: ["sql_query", "rag"],
      sub_queries: { sql_query: "Q4 revenue", rag: "SLA policy" },
      sub_questions: [],
      reasoning: "Round 1 standard plan.",
    },
    evidence: [
      {
        evidence_id: "E1",
        source_type: "sql_query",
        title: "Q4 Revenue",
        content: "4.2M EUR.",
        origin_id: "sql:q4",
        trust_level: "verified_internal",
      },
      {
        evidence_id: "E2",
        source_type: "rag",
        title: "Retention SLA",
        content: "90 days.",
        origin_id: "rag:sla",
        trust_level: "verified_internal",
      },
    ],
    report: {
      query: "Compare Q4 revenue with SLA policy",
      executive_summary: "Revenue hit 4.2M EUR [E1] under 90-day SLA [E2].",
      key_findings: [{ evidence_id: "E1", claim: "Revenue hit 4.2M EUR." }],
      analysis: "Analysis [E1] [E2].",
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1", "E2"],
      generated_by_ai_notice: CANONICAL_ART50_NOTICE,
    },
    citation_validation: { is_valid: true, issues: [], valid_cited_ids: ["E1", "E2"] },
    total_tokens: 800,
    estimated_cost_usd: 0.012,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 200,
    errors: [],
    markdown: "# Report",
    audit_trail: [],
  };
  return Object.assign(base, overrides);
}

describe("runComparison", () => {
  it("computes metric deltas, tool overlap, and evidence origin diffs between two runs", () => {
    const left = makeRun();
    const sharedRagEvidence = left.evidence[1];
    expect(sharedRagEvidence).toBeDefined();
    if (!sharedRagEvidence) {
      throw new Error("Expected second evidence item in fixture.");
    }
    const right = makeRun({
      run_id: "run-b",
      depth: "deep",
      rounds_executed: 2,
      plan: {
        query: left.query,
        tools: ["rag", "confluence"],
        sub_queries: { rag: "SLA policy", confluence: "ADR failover" },
        sub_questions: ["Q1", "Q2"],
        reasoning: "Deep run with Confluence.",
      },
      evidence: [
        sharedRagEvidence,
        {
          evidence_id: "E2",
          source_type: "confluence",
          title: "ADR-014",
          content: "Failover RTO 15m.",
          origin_id: "confluence:adr-014",
          trust_level: "verified_internal",
        },
        {
          evidence_id: "E3",
          source_type: "web_search",
          title: "Market Note",
          content: "Benchmark.",
          origin_id: "https://example.eu/bench",
          url: "https://example.eu/bench",
          trust_level: "external_untrusted",
        },
      ],
      total_tokens: 1450,
      estimated_cost_usd: 0.025,
      steps_executed: 8,
      tool_calls_executed: 3,
      total_duration_ms: 480,
    });

    const diff = compareRuns(left, right);
    expect(diff.tokenDelta).toBe(650);
    expect(diff.durationDeltaMs).toBe(280);
    expect(diff.costDeltaUsd).toBe(0.013);
    expect(diff.stepsDelta).toBe(4);
    expect(diff.toolCallsDelta).toBe(1);
    expect(diff.roundsDelta).toBe(1);
    expect(diff.evidenceDelta).toBe(1);
    expect(diff.sharedTools).toEqual(["rag"]);
    expect(diff.onlyLeftTools).toEqual(["sql_query"]);
    expect(diff.onlyRightTools).toEqual(["confluence"]);
    expect(diff.sharedOrigins).toEqual(["rag:sla"]);
    expect(diff.onlyLeftOrigins).toEqual(["sql:q4"]);
    expect(diff.onlyRightOrigins).toEqual(["confluence:adr-014", "https://example.eu/bench"]);
  });

  it("formats timestamps, signed deltas, and USD costs cleanly", () => {
    expect(formatRunTimestamp("2026-12-28T10:15:30.000Z")).toBe("2026-12-28 10:15:30 UTC");
    expect(formatSignedInteger(120, "tok")).toBe("+120 tok");
    expect(formatSignedInteger(-45, "tok")).toBe("-45 tok");
    expect(formatSignedDurationMs(-150)).toBe("-150 ms");
    expect(formatSignedDurationMs(1250)).toBe("+1.25 s");
    expect(formatUsd(0)).toBe("$0.0000");
    expect(formatUsd(0.032)).toBe("$0.0320");
  });
});
