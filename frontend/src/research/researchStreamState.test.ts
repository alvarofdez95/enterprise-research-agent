import { describe, expect, it } from "vitest";

import type { ResearchStreamEvent } from "../api/stream";
import {
  ALL_RESEARCH_SOURCES,
  createInitialResearchStreamState,
  researchStreamReducer,
} from "./researchStreamState";

function makeEvent(
  event_type: ResearchStreamEvent["event_type"],
  overrides: Partial<ResearchStreamEvent> = {},
): ResearchStreamEvent {
  return {
    event_id: `evt-${event_type}`,
    run_id: "run-state-1",
    timestamp: "2026-12-28T00:00:00Z",
    event_type,
    node: "orchestrator",
    duration_ms: 12,
    status: "ok",
    details: {},
    data: null,
    ...overrides,
  };
}

describe("researchStreamReducer", () => {
  it("tracks all 5 phases including partial tool failure and citation repair loop", () => {
    let state = createInitialResearchStreamState();
    state = researchStreamReducer(state, {
      type: "START_STREAM",
      query: "Compare Q4 revenue with SLA policy",
      depth: "standard",
      enabledSources: [...ALL_RESEARCH_SOURCES],
    });
    expect(state.status).toBe("streaming");
    expect(state.phases.plan.status).toBe("running");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("run_started"),
    });
    expect(state.runId).toBe("run-state-1");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("router_planned", {
        node: "router",
        duration_ms: 18,
        data: {
          plan: {
            query: "Compare Q4 revenue with SLA policy",
            tools: ["sql_query", "web_search"],
            sub_queries: { sql_query: "Q4 revenue", web_search: "SLA benchmark" },
            reasoning: "Combine SQL figures with external context.",
          },
        },
      }),
    });
    expect(state.phases.plan.status).toBe("completed");
    expect(state.phases.tools.status).toBe("running");
    expect(state.tools).toHaveLength(2);

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("tool_executed", {
        node: "execute_tool:sql_query",
        duration_ms: 25,
        details: { tool: "sql_query", evidence_count: 3 },
        data: { tool: "sql_query", evidence_count: 3 },
      }),
    });
    expect(state.phases.tools.status).toBe("running");
    expect(state.tools[0]?.status).toBe("ok");
    expect(state.tools[0]?.evidenceCount).toBe(3);

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("tool_failed", {
        node: "execute_tool:web_search",
        status: "error",
        duration_ms: 15000,
        details: { tool: "web_search", error: "Tool timed out", timed_out: true },
        data: { tool: "web_search", error: "Tool timed out", timed_out: true },
      }),
    });
    expect(state.phases.tools.status).toBe("warning");
    expect(state.tools[1]?.timedOut).toBe(true);
    expect(state.phases.fusion.status).toBe("running");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("evidence_fused", {
        node: "fuse_evidence",
        details: { raw_count: 3, fused_count: 2 },
        data: { evidence: [] },
      }),
    });
    expect(state.phases.fusion.status).toBe("completed");
    expect(state.phases.synthesis.status).toBe("running");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("report_ready", {
        node: "synthesize",
        details: { cited_count: 2 },
      }),
    });
    expect(state.phases.synthesis.status).toBe("completed");
    expect(state.phases.validation.status).toBe("running");

    // First validation fails, triggering bounded citation repair.
    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("citations_validated", {
        node: "validate_citations",
        status: "warning",
        details: { is_valid: false, issue_count: 1 },
        data: {
          citation_validation: {
            is_valid: false,
            issues: [{ code: "unknown_evidence_id", evidence_id: "E9", message: "Unknown ID" }],
            valid_cited_ids: ["E1"],
          },
        },
      }),
    });
    expect(state.phases.validation.status).toBe("warning");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("report_repaired", {
        node: "repair_report",
        details: { attempt: 1, cited_count: 1 },
        data: { attempt: 1 },
      }),
    });
    expect(state.repaired).toBe(true);
    expect(state.repairAttempt).toBe(1);
    expect(state.phases.validation.status).toBe("running");

    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("citations_validated", {
        node: "validate_citations",
        details: { is_valid: true, issue_count: 0 },
        data: {
          citation_validation: { is_valid: true, issues: [], valid_cited_ids: ["E1"] },
        },
      }),
    });
    expect(state.phases.validation.status).toBe("completed");
  });

  it("marks only running phase cancelled on STREAM_CANCELLED", () => {
    let state = researchStreamReducer(createInitialResearchStreamState(), {
      type: "START_STREAM",
      query: "Q",
      depth: "deep",
      enabledSources: ["rag"],
    });
    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("router_planned", {
        data: {
          plan: { query: "Q", tools: ["rag"], sub_queries: {}, reasoning: "RAG only" },
        },
      }),
    });
    state = researchStreamReducer(state, { type: "STREAM_CANCELLED" });

    expect(state.status).toBe("cancelled");
    expect(state.phases.plan.status).toBe("completed");
    expect(state.phases.tools.status).toBe("cancelled");
    expect(state.phases.fusion.status).toBe("pending");
  });

  it("advances researchRound and queues follow-up tools on deep_round_planned", () => {
    let state = researchStreamReducer(createInitialResearchStreamState(), {
      type: "START_STREAM",
      query: "Compare Q4 revenue and SLA policy",
      depth: "deep",
      enabledSources: [...ALL_RESEARCH_SOURCES],
    });
    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("router_planned", {
        node: "router",
        data: {
          plan: {
            query: "Compare Q4 revenue and SLA policy",
            tools: ["sql_query"],
            sub_queries: { sql_query: "Q4 revenue" },
            sub_questions: ["What was Q4 revenue?"],
            reasoning: "Round 1 SQL.",
          },
        },
      }),
    });
    state = researchStreamReducer(state, {
      type: "STREAM_EVENT",
      event: makeEvent("deep_round_planned", {
        node: "plan_followup",
        duration_ms: 14,
        details: { round: 2 },
        data: {
          round: 2,
          plan: {
            query: "Compare Q4 revenue and SLA policy",
            tools: ["rag"],
            sub_queries: { rag: "SLA retention" },
            sub_questions: ["What SLA applies?"],
            reasoning: "Round 2 RAG.",
          },
          merged_plan: {
            query: "Compare Q4 revenue and SLA policy",
            tools: ["sql_query", "rag"],
            sub_queries: { sql_query: "Q4 revenue", rag: "SLA retention" },
            sub_questions: ["What was Q4 revenue?", "What SLA applies?"],
            reasoning: "Round 1 SQL. [Round 2] Round 2 RAG.",
          },
        },
      }),
    });

    expect(state.researchRound).toBe(2);
    expect(state.plan?.tools).toEqual(["sql_query", "rag"]);
    expect(state.tools.find((t) => t.tool === "rag")?.status).toBe("running");
    expect(state.phases.tools.status).toBe("running");
    expect(state.phases.synthesis.status).toBe("pending");
  });
});
