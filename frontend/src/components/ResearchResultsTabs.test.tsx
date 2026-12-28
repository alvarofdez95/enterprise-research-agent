import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { GraphStructureResponse, ResearchResponse } from "../api/client";
import { createApiClient } from "../api/client";
import { AuthContext, type AuthContextValue } from "../auth/useAuth";
import { CANONICAL_ART50_NOTICE } from "../research/citations";
import { ResearchResultsTabs } from "./ResearchResultsTabs";

const MOCK_GRAPH_RESPONSE: GraphStructureResponse = {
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
    "\t__start__([<p>__start__</p>]):::first",
    "\trouter(router)",
    "\texecute_tool(execute_tool)",
    "\tfuse_evidence(fuse_evidence)",
    "\tsynthesize(synthesize)",
    "\tvalidate_citations(validate_citations)",
    "\trepair_report(repair_report)",
    "\t__end__([<p>__end__</p>]):::last",
    "\t__start__ --> router;",
    "\trouter -.-> execute_tool;",
    "\trouter -.-> fuse_evidence;",
    "\texecute_tool --> fuse_evidence;",
    "\tfuse_evidence --> synthesize;",
    "\tsynthesize --> validate_citations;",
    "\tvalidate_citations -.-> __end__;",
    "\tvalidate_citations -.-> repair_report;",
    "\trepair_report --> validate_citations;",
  ].join("\n"),
};

function makeResultWithAudit(): ResearchResponse {
  return {
    run_id: "run-tabs-1",
    depth: "standard",
    rounds_executed: 1,
    query: "Compare Q4 revenue with retention policy",
    plan: {
      query: "Compare Q4 revenue with retention policy",
      tools: ["sql_query", "rag"],
      sub_queries: {
        sql_query: "Q4 enterprise cloud revenue by region",
        rag: "analytics data retention SLA policy",
      },
      reasoning: "SQL provides authoritative Q4 revenue and RAG provides the retention SLA.",
    },
    evidence: [
      {
        evidence_id: "E1",
        source_type: "sql_query",
        title: "Q4 Revenue",
        content: "4.2M EUR total.",
        origin_id: "sql:q4",
        trust_level: "verified_internal",
      },
    ],
    report: {
      query: "Compare Q4 revenue with retention policy",
      executive_summary: "Revenue reached 4.2M EUR [E1].",
      key_findings: [{ evidence_id: "E1", claim: "Revenue reached 4.2M EUR." }],
      analysis: "Analysis grounded in [E1].",
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1"],
      generated_by_ai_notice: CANONICAL_ART50_NOTICE,
    },
    citation_validation: {
      is_valid: true,
      issues: [],
      valid_cited_ids: ["E1"],
    },
    total_tokens: 1018,
    estimated_cost_usd: 0,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 195,
    errors: [],
    markdown: "# Report\n\nRevenue reached 4.2M EUR [E1].",
    audit_trail: [
      {
        event_id: "a1",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.000Z",
        event_type: "run_started",
        node: "orchestrator",
        duration_ms: 0,
        status: "ok",
        details: { llm_provider: "mock" },
      },
      {
        event_id: "a2",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.025Z",
        event_type: "router_planned",
        node: "router",
        duration_ms: 25,
        status: "ok",
        details: { total_tokens: 215, model: "claude-sonnet-4-6" },
      },
      {
        event_id: "a3",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.060Z",
        event_type: "tool_executed",
        node: "execute_tool:sql_query",
        duration_ms: 35,
        status: "ok",
        details: { tool: "sql_query", evidence_count: 1 },
      },
      {
        event_id: "a4",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.095Z",
        event_type: "tool_failed",
        node: "execute_tool:rag",
        duration_ms: 35,
        status: "warning",
        details: { tool: "rag", error: "No matching docs found" },
      },
      {
        event_id: "a5",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.100Z",
        event_type: "evidence_fused",
        node: "fuse_evidence",
        duration_ms: 5,
        status: "ok",
        details: { raw_count: 1, fused_count: 1 },
      },
      {
        event_id: "a6",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.185Z",
        event_type: "report_synthesized",
        node: "synthesize",
        duration_ms: 85,
        status: "ok",
        details: { total_tokens: 1018, model: "claude-sonnet-4-6" },
      },
      {
        event_id: "a7",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.195Z",
        event_type: "citations_validated",
        node: "validate_citations",
        duration_ms: 10,
        status: "ok",
        details: { is_valid: true, issue_count: 0 },
      },
      {
        event_id: "a8",
        run_id: "run-tabs-1",
        timestamp: "2026-12-28T09:00:00.195Z",
        event_type: "run_completed",
        node: "orchestrator",
        duration_ms: 195,
        status: "warning",
        details: { total_tokens: 1018 },
      },
    ],
  };
}

function renderTabs(result: ResearchResponse) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const apiClient = createApiClient(() => "era_tabs_token", "http://test-api.local");
  const authValue: AuthContextValue = {
    token: "era_tabs_token",
    session: {
      authMethod: "api_key",
      subject: null,
      tenantId: "acme",
      role: "user",
      tokenPreview: "era_...oken",
    },
    isAuthenticated: true,
    apiBaseUrl: "http://test-api.local",
    apiClient,
    login: vi.fn(),
    logout: vi.fn(),
  };

  return render(
    <QueryClientProvider client={queryClient}>
      <AuthContext.Provider value={authValue}>
        <ResearchResultsTabs result={result} />
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

describe("ResearchResultsTabs (Plan, Audit, and Graph views)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("navigates across Report, Plan, Audit, and Graph tabs and renders /graph topology", async () => {
    const user = userEvent.setup();
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify(MOCK_GRAPH_RESPONSE), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    renderTabs(makeResultWithAudit());

    // Default tab is Report.
    expect(screen.getByTestId("research-result-summary")).toBeInTheDocument();

    // Switch to Plan tab: displays reasoning, sub-queries, correlated tool status, and unused sources.
    await user.click(screen.getByRole("tab", { name: /^Plan/i }));
    const planPanel = screen.getByTestId("plan-panel");
    expect(planPanel).toHaveTextContent(
      "SQL provides authoritative Q4 revenue and RAG provides the retention SLA.",
    );
    expect(screen.getByTestId("plan-tool-sql_query")).toHaveTextContent(
      "Q4 enterprise cloud revenue by region",
    );
    expect(screen.getByTestId("plan-tool-sql_query")).toHaveTextContent("1 evidence item");
    expect(screen.getByTestId("plan-tool-rag")).toHaveTextContent("No matching docs found");
    expect(planPanel).toHaveTextContent("Web Search");
    expect(planPanel).toHaveTextContent("MCP Tools");

    // Switch to Audit tab: displays latency chart, incremental token chart, timeline, and status filter.
    await user.click(screen.getByRole("tab", { name: /^Audit/i }));
    expect(screen.getByTestId("audit-panel")).toBeInTheDocument();
    expect(screen.getByTestId("audit-latency-chart")).toHaveTextContent("Synthesize");
    const tokensChart = screen.getByTestId("audit-tokens-chart");
    expect(tokensChart).toHaveTextContent("215 tok");
    expect(tokensChart).toHaveTextContent("803 tok");
    expect(screen.getByTestId("audit-timeline").children).toHaveLength(8);

    await user.click(screen.getByRole("button", { name: /^warning$/i }));
    expect(screen.getByTestId("audit-timeline").children).toHaveLength(2);

    // Switch to Graph tab: fetches GET /graph, renders SVG nodes/edges, overlays execution, shows Mermaid.
    await user.click(screen.getByRole("tab", { name: /^Graph/i }));
    const svg = await screen.findByTestId("graph-topology-svg");
    expect(svg).toBeInTheDocument();
    expect(screen.getByTestId("graph-node-router")).toHaveAttribute("data-visited", "true");
    expect(screen.getByTestId("graph-node-execute_tool")).toHaveAttribute("data-visited", "true");
    expect(screen.getByTestId("graph-node-repair_report")).toHaveAttribute("data-visited", "false");
    expect(screen.getByTestId("graph-edge-router->execute_tool")).toHaveAttribute(
      "data-edge-style",
      "conditional",
    );

    await user.click(screen.getByRole("button", { name: /View Mermaid source/i }));
    expect(screen.getByTestId("graph-mermaid-source")).toHaveTextContent(
      "validate_citations -.-> repair_report;",
    );

    await user.click(screen.getByRole("button", { name: /Copy Mermaid/i }));
    expect(writeTextMock).toHaveBeenCalledWith(MOCK_GRAPH_RESPONSE.mermaid);
  });

  it("handles /graph API error cleanly with retry action", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: { code: "internal_server_error", message: "Graph unavailable", run_id: "r1" },
          }),
          { status: 500, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(MOCK_GRAPH_RESPONSE), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    renderTabs(makeResultWithAudit());
    await user.click(screen.getByRole("tab", { name: /^Graph/i }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Unable to fetch compiled graph structure/i,
    );

    await user.click(screen.getByRole("button", { name: /Retry/i }));
    expect(await screen.findByTestId("graph-topology-svg")).toBeInTheDocument();
  });
});
