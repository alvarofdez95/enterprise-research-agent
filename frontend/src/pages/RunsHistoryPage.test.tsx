import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { RunDetailResponse, StoredRunSummary } from "../api/client";
import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { CANONICAL_ART50_NOTICE } from "../research/citations";

function makeSummary(
  runId: string,
  query: string,
  overrides: Partial<StoredRunSummary> = {},
): StoredRunSummary {
  const base: StoredRunSummary = {
    run_id: runId,
    tenant_id: "acme",
    query,
    status: "ok",
    total_tokens: 640,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 180,
    citations_valid: true,
    error_count: 0,
    created_at: "2026-12-28T11:00:00Z",
  };
  return Object.assign(base, overrides);
}

function makeDetail(
  runId: string,
  query: string,
  overrides: Partial<RunDetailResponse> = {},
): RunDetailResponse {
  const base: RunDetailResponse = {
    run_id: runId,
    trace_id: "abcdef1234567890abcdef1234567890",
    conversation_id: null,
    tenant_id: "acme",
    status: "ok",
    created_at: "2026-12-28T11:00:00Z",
    depth: "standard",
    rounds_executed: 1,
    query,
    plan: {
      query,
      tools: ["sql_query", "rag"],
      sub_queries: { sql_query: "Q4 revenue", rag: "SLA retention" },
      sub_questions: [],
      reasoning: "SQL and RAG answer the query.",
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
    ],
    report: {
      query,
      executive_summary: `Summary for ${runId} grounded in [E1].`,
      key_findings: [{ evidence_id: "E1", claim: `Finding for ${runId}.` }],
      analysis: `Detailed analysis for ${runId} [E1].`,
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1"],
      generated_by_ai_notice: CANONICAL_ART50_NOTICE,
    },
    citation_validation: { is_valid: true, issues: [], valid_cited_ids: ["E1"] },
    total_tokens: 640,
    estimated_cost_usd: 0.008,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 180,
    errors: [],
    markdown: `# Report ${runId}\n\nSummary for ${runId} grounded in [E1].`,
    audit_trail: [],
  };
  return Object.assign(base, overrides);
}

async function renderAuthenticatedAt(initialPath: string) {
  const user = userEvent.setup();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider apiBaseUrlOverride="http://test-api.local">
        <MemoryRouter
          initialEntries={[initialPath]}
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        >
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );

  const tokenInput = await screen.findByLabelText(/API Key or JWT/i);
  await user.type(tokenInput, "era_runs_ui_key");
  await user.click(screen.getByRole("button", { name: /^Sign in$/i }));
  return { user };
}

describe("RunsHistoryPage, RunDetailPage, and RunComparePage (U5)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("lists, searches, paginates, and deletes runs from /runs", async () => {
    let store: StoredRunSummary[] = [
      makeSummary("run-01", "Compare Q4 Enterprise revenue and SLA", {
        total_tokens: 720,
        total_duration_ms: 210,
      }),
      makeSummary("run-02", "Audit GDPR erasure compliance workflow", {
        status: "warning",
        citations_valid: false,
        total_tokens: 950,
        total_duration_ms: 340,
      }),
      makeSummary("run-03", "Confluence ADR-014 failover runbook summary", {
        total_tokens: 510,
        total_duration_ms: 120,
      }),
    ];

    const capturedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const req = input instanceof Request ? input : new Request(String(input));
      const url = new URL(req.url);
      capturedUrls.push(`${req.method} ${url.pathname}${url.search}`);

      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/runs" && req.method === "GET") {
        const limit = Number(url.searchParams.get("limit") ?? "10");
        const offset = Number(url.searchParams.get("offset") ?? "0");
        const search = (url.searchParams.get("search") ?? "").toLowerCase();
        const filtered = search
          ? store.filter((r) => r.query.toLowerCase().includes(search))
          : store;
        const pageItems =
          !search && offset === 10
            ? [makeSummary("run-11", "Second page persisted run", { total_tokens: 410 })]
            : filtered.slice(offset, offset + limit);
        const total = !search && limit === 10 && store.length === 3 ? 12 : filtered.length;
        return new Response(JSON.stringify({ items: pageItems, total, limit, offset }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname.startsWith("/runs/") && req.method === "DELETE") {
        const id = url.pathname.slice("/runs/".length);
        store = store.filter((item) => item.run_id !== id);
        return new Response(JSON.stringify({ deleted: true, run_id: id }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({ error: { code: "not_found", message: "Not found", run_id: "r" } }),
        {
          status: 404,
          headers: { "Content-Type": "application/json" },
        },
      );
    });

    const { user } = await renderAuthenticatedAt("/runs");

    expect(await screen.findByRole("heading", { name: /Run History/i })).toBeInTheDocument();
    expect(await screen.findByTestId("run-row-run-01")).toHaveTextContent("720");
    expect(screen.getByTestId("run-row-run-02")).toHaveTextContent("warning");
    expect(screen.getByTestId("run-row-run-02")).toHaveTextContent("acme");
    expect(screen.getByTestId("runs-pagination-summary")).toHaveTextContent("Showing 1 to 3 of 12");

    // Pagination Next updates offset to 10.
    await user.click(screen.getByRole("button", { name: /^Next$/i }));
    await waitFor(() => {
      expect(capturedUrls.some((u) => u.includes("GET /runs?limit=10&offset=10"))).toBe(true);
    });
    await user.click(screen.getByRole("button", { name: /^Previous$/i }));
    await screen.findByTestId("run-row-run-01");

    // Search filters by query text and resets offset to 0.
    await user.type(screen.getByLabelText(/Search queries/i), "GDPR");
    await user.click(screen.getByRole("button", { name: /^Search$/i }));
    await waitFor(() => {
      expect(screen.queryByTestId("run-row-run-01")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("run-row-run-02")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Clear$/i }));
    expect(await screen.findByTestId("run-row-run-03")).toBeInTheDocument();

    // Two-step delete removes run-02 and displays confirmation status.
    await user.click(screen.getByRole("button", { name: /Delete run run-02/i }));
    await user.click(screen.getByRole("button", { name: /^Confirm$/i }));
    expect(await screen.findByTestId("runs-status-banner")).toHaveTextContent(
      "Deleted run run-02.",
    );
    await waitFor(() => {
      expect(screen.queryByTestId("run-row-run-02")).not.toBeInTheDocument();
    });
  });

  it("opens /runs/:runId detail with ResearchResultsTabs and compares two selected runs side by side", async () => {
    const summaryA = makeSummary("run-std", "Compare Q4 revenue with SLA", {
      total_tokens: 640,
      total_duration_ms: 180,
    });
    const summaryB = makeSummary("run-deep", "Compare Q4 revenue with SLA (deep)", {
      total_tokens: 1320,
      total_duration_ms: 420,
    });
    const summaryC = makeSummary("run-third", "Third run", {
      total_tokens: 400,
      total_duration_ms: 95,
    });

    const detailA = makeDetail("run-std", summaryA.query, {
      depth: "standard",
      rounds_executed: 1,
      total_tokens: 640,
      total_duration_ms: 180,
    });
    const detailB = makeDetail("run-deep", summaryB.query, {
      depth: "deep",
      rounds_executed: 2,
      total_tokens: 1320,
      total_duration_ms: 420,
      plan: {
        query: summaryB.query,
        tools: ["sql_query", "rag", "confluence"],
        sub_queries: { sql_query: "Q4", rag: "SLA", confluence: "ADR" },
        sub_questions: ["Q1", "Q2"],
        reasoning: "Deep multi-round routing.",
      },
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const req = input instanceof Request ? input : new Request(String(input));
      const url = new URL(req.url);
      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/runs") {
        return new Response(
          JSON.stringify({
            items: [summaryA, summaryB, summaryC],
            total: 3,
            limit: 10,
            offset: 0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname === "/runs/run-std") {
        return new Response(JSON.stringify(detailA), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/runs/run-deep") {
        return new Response(JSON.stringify(detailB), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({ error: { code: "not_found", message: "Not found", run_id: "r" } }),
        {
          status: 404,
          headers: { "Content-Type": "application/json" },
        },
      );
    });

    const { user } = await renderAuthenticatedAt("/runs");

    // Select two runs -> 3rd checkbox becomes disabled, Compare runs navigates to /runs/compare.
    await user.click(await screen.findByLabelText(/Select run run-std for comparison/i));
    await user.click(screen.getByLabelText(/Select run run-deep for comparison/i));
    expect(screen.getByLabelText(/Select run run-third for comparison/i)).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /^Compare runs$/i }));

    expect(await screen.findByTestId("run-comparison-view")).toBeInTheDocument();
    expect(screen.getByTestId("compare-card-a")).toHaveTextContent("run-std");
    expect(screen.getByTestId("compare-card-b")).toHaveTextContent("run-deep");
    expect(screen.getByText("+680 tok")).toBeInTheDocument();
    expect(screen.getByText("+240 ms")).toBeInTheDocument();
    expect(screen.getByTestId("compare-report-a")).toHaveTextContent("Summary for run-std");
    expect(screen.getByTestId("compare-report-b")).toHaveTextContent("Summary for run-deep");

    // Swap A / B reverses cards cleanly.
    await user.click(screen.getByRole("button", { name: /Swap A \/ B/i }));
    await waitFor(() => {
      expect(screen.getByTestId("compare-card-a")).toHaveTextContent("run-deep");
      expect(screen.getByTestId("compare-card-b")).toHaveTextContent("run-std");
    });

    // Open Run A detail -> renders RunDetailPage with ResearchResultsTabs.
    const openLinks = screen.getAllByRole("link", { name: /Open detail/i });
    const firstLink = openLinks[0];
    expect(firstLink).toBeDefined();
    if (firstLink) {
      await user.click(firstLink);
    }
    expect(await screen.findByTestId("run-detail-header")).toHaveTextContent("run-deep");
    expect(screen.getByTestId("research-results-tabs")).toBeInTheDocument();
    expect(screen.getByTestId("research-result-summary")).toHaveTextContent("Summary for run-deep");
  });

  it("shows guidance banner on /runs/compare when two distinct runs are not specified", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    await renderAuthenticatedAt("/runs/compare?a=same-id&b=same-id");

    expect(await screen.findByTestId("compare-invalid-selection")).toHaveTextContent(
      /Select two distinct runs to compare/i,
    );
  });
});
