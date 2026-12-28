import { describe, expect, it } from "vitest";

import type { AuditEvent, GraphStructureResponse } from "../api/client";
import {
  extractNodeLatencyMetrics,
  extractStageTokenMetrics,
  extractToolAuditSummaries,
  summarizeGraphExecution,
} from "./auditMetrics";
import { buildGraphLayout, parseMermaidEdgeStyles } from "./graphLayout";

const SAMPLE_AUDIT_TRAIL: AuditEvent[] = [
  {
    event_id: "ev-1",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.000Z",
    event_type: "run_started",
    node: "orchestrator",
    duration_ms: 0,
    status: "ok",
    details: { llm_provider: "mock" },
  },
  {
    event_id: "ev-2",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.020Z",
    event_type: "router_planned",
    node: "router",
    duration_ms: 20,
    status: "ok",
    details: { total_tokens: 215, provider: "mock", model: "claude-sonnet-4-6" },
  },
  {
    event_id: "ev-3",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.055Z",
    event_type: "tool_executed",
    node: "execute_tool:sql_query",
    duration_ms: 35,
    status: "ok",
    details: { tool: "sql_query", evidence_count: 2 },
  },
  {
    event_id: "ev-4",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.090Z",
    event_type: "tool_failed",
    node: "execute_tool:web_search",
    duration_ms: 70,
    status: "warning",
    details: { tool: "web_search", error: "Timed out", timed_out: true },
  },
  {
    event_id: "ev-5",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.095Z",
    event_type: "evidence_fused",
    node: "fuse_evidence",
    duration_ms: 5,
    status: "ok",
    details: { raw_count: 2, fused_count: 2 },
  },
  {
    event_id: "ev-6",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.180Z",
    event_type: "report_synthesized",
    node: "synthesize",
    duration_ms: 85,
    status: "ok",
    details: { total_tokens: 1018, provider: "mock", model: "claude-sonnet-4-6" },
  },
  {
    event_id: "ev-7",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.220Z",
    event_type: "report_repaired",
    node: "repair_report",
    duration_ms: 40,
    status: "ok",
    details: { attempt: 1, total_tokens: 1350, provider: "mock", model: "claude-sonnet-4-6" },
  },
  {
    event_id: "ev-8",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.225Z",
    event_type: "citations_validated",
    node: "validate_citations",
    duration_ms: 5,
    status: "ok",
    details: { is_valid: true, issue_count: 0 },
  },
  {
    event_id: "ev-9",
    run_id: "run-audit-1",
    timestamp: "2026-12-28T09:00:00.225Z",
    event_type: "run_completed",
    node: "orchestrator",
    duration_ms: 225,
    status: "warning",
    details: { total_tokens: 1350 },
  },
];

const SAMPLE_GRAPH: GraphStructureResponse = {
  nodes: [
    "__end__",
    "__start__",
    "execute_tool",
    "fuse_evidence",
    "repair_report",
    "router",
    "synthesize",
    "validate_citations",
  ],
  edges: [
    ["__start__", "router"],
    ["execute_tool", "fuse_evidence"],
    ["fuse_evidence", "synthesize"],
    ["repair_report", "validate_citations"],
    ["router", "execute_tool"],
    ["router", "fuse_evidence"],
    ["synthesize", "validate_citations"],
    ["validate_citations", "__end__"],
    ["validate_citations", "repair_report"],
  ],
  mermaid: [
    "graph TD;",
    "\t__start__ --> router;",
    "\texecute_tool --> fuse_evidence;",
    "\tfuse_evidence --> synthesize;",
    "\trepair_report --> validate_citations;",
    "\trouter -.-> execute_tool;",
    "\trouter -.-> fuse_evidence;",
    "\tsynthesize --> validate_citations;",
    "\tvalidate_citations -.-> __end__;",
    "\tvalidate_citations -.-> repair_report;",
  ].join("\n"),
};

describe("auditMetrics", () => {
  it("computes non-overlapping per-stage token deltas from cumulative backend totals", () => {
    const stages = extractStageTokenMetrics(SAMPLE_AUDIT_TRAIL);
    expect(
      stages.map((s) => ({ node: s.node, tokens: s.tokens, cumulative: s.cumulativeTokens })),
    ).toEqual([
      { node: "router", tokens: 215, cumulative: 215 },
      { node: "synthesize", tokens: 803, cumulative: 1018 },
      { node: "repair_report", tokens: 332, cumulative: 1350 },
    ]);
  });

  it("extracts per-node latency rows excluding run_started and run_completed wrappers", () => {
    const rows = extractNodeLatencyMetrics(SAMPLE_AUDIT_TRAIL);
    expect(rows.map((r) => r.node)).toEqual([
      "router",
      "execute_tool:sql_query",
      "execute_tool:web_search",
      "fuse_evidence",
      "synthesize",
      "repair_report",
      "validate_citations",
    ]);
  });

  it("indexes tool outcomes and aggregates parallel execute_tool visits for graph overlay", () => {
    const toolSummaries = extractToolAuditSummaries(SAMPLE_AUDIT_TRAIL);
    expect(toolSummaries.get("sql_query")).toMatchObject({
      status: "ok",
      evidenceCount: 2,
      durationMs: 35,
    });
    expect(toolSummaries.get("web_search")).toMatchObject({
      status: "warning",
      timedOut: true,
      error: "Timed out",
    });

    const graphStats = summarizeGraphExecution(SAMPLE_AUDIT_TRAIL);
    expect(graphStats.get("execute_tool")).toEqual({
      visits: 2,
      totalDurationMs: 105,
      status: "warning",
    });
    expect(graphStats.get("repair_report")?.visits).toBe(1);
    expect(graphStats.get("__start__")?.visits).toBe(1);
    expect(graphStats.get("__end__")?.visits).toBe(1);
  });
});

describe("graphLayout", () => {
  it("parses solid vs conditional Mermaid edges and computes deterministic DAG positions", () => {
    const styles = parseMermaidEdgeStyles(SAMPLE_GRAPH.mermaid);
    expect(styles.get("__start__->router")).toBe("solid");
    expect(styles.get("router->execute_tool")).toBe("conditional");
    expect(styles.get("validate_citations->repair_report")).toBe("conditional");
    expect(styles.get("repair_report->validate_citations")).toBe("solid");

    const layout = buildGraphLayout(SAMPLE_GRAPH);
    expect(layout.nodes).toHaveLength(8);
    expect(layout.edges).toHaveLength(9);
    expect(layout.width).toBeGreaterThan(400);
    expect(layout.height).toBeGreaterThan(400);

    const repairReturn = layout.edges.find((e) => e.id === "repair_report->validate_citations");
    expect(repairReturn?.isBackEdge).toBe(true);
    const conditionalEdge = layout.edges.find((e) => e.id === "router->execute_tool");
    expect(conditionalEdge?.style).toBe("conditional");
  });

  it("handles deep_round_planned tokens and plan_followup back-edges in graphLayout", () => {
    const deepTrail: AuditEvent[] = [
      ...SAMPLE_AUDIT_TRAIL.slice(0, 6),
      {
        event_id: "ev-deep-1",
        run_id: "run-audit-1",
        timestamp: "2026-12-28T09:00:00.210Z",
        event_type: "deep_round_planned",
        node: "plan_followup",
        duration_ms: 18,
        status: "ok",
        details: { round: 2, total_tokens: 1218, provider: "mock", model: "claude-sonnet-4-6" },
      },
    ];
    const stages = extractStageTokenMetrics(deepTrail);
    expect(stages.at(-1)).toMatchObject({
      node: "plan_followup",
      label: "Plan Follow-up",
      tokens: 200,
      cumulativeTokens: 1218,
    });

    const deepGraph: GraphStructureResponse = {
      nodes: [...SAMPLE_GRAPH.nodes, "fallback_tool", "plan_followup"],
      edges: [
        ...SAMPLE_GRAPH.edges,
        ["fuse_evidence", "fallback_tool"],
        ["fallback_tool", "fuse_evidence"],
        ["validate_citations", "plan_followup"],
        ["plan_followup", "execute_tool"],
        ["plan_followup", "fuse_evidence"],
      ],
      mermaid: `${SAMPLE_GRAPH.mermaid}\n\tvalidate_citations -.-> plan_followup;\n\tplan_followup -.-> execute_tool;`,
    };
    const layout = buildGraphLayout(deepGraph);
    expect(layout.nodes.find((n) => n.id === "plan_followup")?.label).toBe("Plan Follow-up");
    const followupLoop = layout.edges.find((e) => e.id === "plan_followup->execute_tool");
    expect(followupLoop?.isBackEdge).toBe(true);
  });
});
