import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ResearchResponse } from "../api/client";
import type { ResearchStreamEvent } from "../api/stream";
import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";

function encodeSse(event: ResearchStreamEvent): Uint8Array {
  const encoder = new TextEncoder();
  return encoder.encode(
    `id: ${event.event_id}\nevent: ${event.event_type}\ndata: ${JSON.stringify(event)}\n\n`,
  );
}

function makeFinalResponse(runId: string, query: string): ResearchResponse {
  return {
    run_id: runId,
    depth: "standard",
    rounds_executed: 1,
    query,
    plan: {
      query,
      tools: ["sql_query", "rag"],
      sub_queries: {
        sql_query: "Q4 enterprise revenue",
        rag: "data retention SLA policy",
      },
      reasoning: "Needs SQL revenue rows and internal RAG policy documentation.",
    },
    evidence: [
      {
        evidence_id: "E1",
        source_type: "sql_query",
        title: "Q4 Revenue Summary",
        content: "Enterprise Cloud Q4 revenue was 4.2M EUR.",
        origin_id: "sql:rev_q4",
        trust_level: "verified_internal",
      },
      {
        evidence_id: "E2",
        source_type: "rag",
        title: "Data Retention Policy",
        content: "Retention period is 90 days for standard analytics logs.",
        origin_id: "rag:policy_90d",
        trust_level: "verified_internal",
      },
    ],
    report: {
      query,
      executive_summary: "Q4 revenue reached 4.2M EUR [E1] under the 90-day SLA policy [E2].",
      key_findings: [
        { evidence_id: "E1", claim: "Enterprise Cloud Q4 revenue reached 4.2M EUR." },
        { evidence_id: "E2", claim: "Standard analytics logs follow a 90-day retention SLA." },
      ],
      analysis: "Combined analysis referencing [E1] and [E2].",
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1", "E2"],
      generated_by_ai_notice:
        "AI-assisted research output (EU AI Act Art. 50 notice). Verify cited sources before high-impact decisions.",
    },
    citation_validation: {
      is_valid: true,
      issues: [],
      valid_cited_ids: ["E1", "E2"],
    },
    total_tokens: 610,
    estimated_cost_usd: 0,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 210,
    errors: [],
    markdown: [
      `# Research Report: ${query}`,
      "",
      "## Executive Summary",
      "Q4 revenue reached 4.2M EUR [E1] under the 90-day SLA policy [E2].",
      "",
      "*AI-assisted research output (EU AI Act Art. 50 notice). Verify cited sources before high-impact decisions.*",
    ].join("\n"),
    audit_trail: [],
  };
}

async function renderAuthenticatedResearchPage() {
  const user = userEvent.setup();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider apiBaseUrlOverride="http://test-api.local">
        <MemoryRouter
          initialEntries={["/research"]}
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        >
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );

  // Unauthenticated redirect -> /login; sign in with an in-memory API key.
  const tokenInput = await screen.findByLabelText(/API Key or JWT/i);
  await user.type(tokenInput, "era_live_test_key");
  await user.click(screen.getByRole("button", { name: /^Sign in$/i }));
  await screen.findByRole("heading", { name: /Live Research/i });

  return { user };
}

describe("ResearchPage live streaming UI", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("validates blank query, enforces 2000-char limit, depth selector, and source toggles", async () => {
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

    const { user } = await renderAuthenticatedResearchPage();

    expect(screen.getByTestId("research-empty-state")).toBeInTheDocument();
    const textarea = screen.getByLabelText(/Research question/i);
    expect(textarea).toHaveAttribute("maxLength", "2000");
    expect(screen.getByTestId("query-char-counter")).toHaveTextContent("0 / 2000");

    // Blank submission triggers inline error.
    await user.click(screen.getByRole("button", { name: /Run research/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/Enter a research question/i);

    // Select Deep mode and verify live multi-round hint appears.
    await user.click(screen.getByRole("radio", { name: /Deep/i }));
    expect(screen.getByRole("radio", { name: /Deep/i })).toHaveAttribute("aria-checked", "true");
    expect(
      screen.getByText(/Deep mode decomposes the question into sub-questions/i),
    ).toBeInTheDocument();

    // Clicking a sample query populates textarea and counter.
    await user.click(screen.getByRole("button", { name: /Compare Q4 Enterprise Cloud revenue/i }));
    expect((textarea as HTMLTextAreaElement).value).toContain(
      "Compare Q4 Enterprise Cloud revenue",
    );

    // Disable all 5 sources -> validation prevents running with 0 sources.
    for (const label of [
      /SQL Database/i,
      /Internal RAG/i,
      /Web Search/i,
      /MCP Tools/i,
      /Confluence Wiki/i,
    ]) {
      await user.click(screen.getByRole("button", { name: label }));
    }
    await user.click(screen.getByRole("button", { name: /Run research/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Select at least one research source/i,
    );
  });

  it("streams live SSE events through all 5 stepper phases and renders completed report summary", async () => {
    let streamController: ReadableStreamDefaultController<Uint8Array> | null = null;
    const queryText = "Compare Q4 revenue and SLA policy";
    const finalResponse = makeFinalResponse("run-e2e-1", queryText);

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/research/stream")) {
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            streamController = controller;
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { user } = await renderAuthenticatedResearchPage();

    await user.type(screen.getByLabelText(/Research question/i), queryText);
    await user.click(screen.getByRole("button", { name: /Run research/i }));

    await waitFor(() => {
      expect(streamController).not.toBeNull();
    });
    expect(screen.getByTestId("phase-plan")).toHaveAttribute("data-status", "running");

    await act(async () => {
      streamController?.enqueue(
        encodeSse({
          event_id: "e1",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:00Z",
          event_type: "run_started",
          node: "orchestrator",
          duration_ms: 0,
          status: "ok",
          details: {},
          data: null,
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e2",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:01Z",
          event_type: "router_planned",
          node: "router",
          duration_ms: 24,
          status: "ok",
          details: { tool_count: 2 },
          data: { plan: finalResponse.plan },
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByTestId("phase-plan")).toHaveAttribute("data-status", "completed");
      expect(screen.getByTestId("phase-tools")).toHaveAttribute("data-status", "running");
    });
    expect(screen.getByTestId("tool-card-sql_query")).toHaveAttribute("data-status", "running");
    expect(screen.getByTestId("tool-card-rag")).toHaveAttribute("data-status", "running");

    await act(async () => {
      streamController?.enqueue(
        encodeSse({
          event_id: "e3",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:02Z",
          event_type: "tool_executed",
          node: "execute_tool:sql_query",
          duration_ms: 35,
          status: "ok",
          details: { tool: "sql_query", evidence_count: 1 },
          data: { tool: "sql_query", evidence_count: 1 },
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e4",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:02Z",
          event_type: "tool_executed",
          node: "execute_tool:rag",
          duration_ms: 42,
          status: "ok",
          details: { tool: "rag", evidence_count: 1 },
          data: { tool: "rag", evidence_count: 1 },
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e5",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:03Z",
          event_type: "evidence_fused",
          node: "fuse_evidence",
          duration_ms: 5,
          status: "ok",
          details: { raw_count: 2, fused_count: 2 },
          data: { evidence: finalResponse.evidence },
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e6",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:04Z",
          event_type: "report_ready",
          node: "synthesize",
          duration_ms: 85,
          status: "ok",
          details: { cited_count: 2 },
          data: { report: finalResponse.report },
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e7",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:05Z",
          event_type: "citations_validated",
          node: "validate_citations",
          duration_ms: 4,
          status: "ok",
          details: { is_valid: true, issue_count: 0 },
          data: { citation_validation: finalResponse.citation_validation },
        }),
      );
      streamController?.enqueue(
        encodeSse({
          event_id: "e8",
          run_id: "run-e2e-1",
          timestamp: "2026-12-28T00:00:05Z",
          event_type: "run_completed",
          node: "orchestrator",
          duration_ms: 210,
          status: "ok",
          details: { total_tokens: 610 },
          data: { result: finalResponse },
        }),
      );
      streamController?.close();
    });

    const summary = await screen.findByTestId("research-result-summary");
    expect(summary).toHaveTextContent("Q4 revenue reached 4.2M EUR");
    expect(summary).toHaveTextContent("EU AI Act Art. 50 notice");
    expect(summary).toHaveTextContent("Citations verified");

    // Clicking an inline citation in the streamed report opens the verifiable evidence drawer.
    await user.click(screen.getByTestId("citation-link-E1"));
    expect(await screen.findByTestId("evidence-drawer")).toHaveTextContent("Q4 Revenue Summary");

    // Plan and Audit tabs are available immediately for the completed run.
    await user.click(screen.getByRole("tab", { name: /^Plan/i }));
    expect(screen.getByTestId("plan-panel")).toHaveTextContent(
      "Needs SQL revenue rows and internal RAG policy documentation.",
    );
    await user.click(screen.getByRole("tab", { name: /^Audit/i }));
    expect(screen.getByTestId("audit-panel")).toBeInTheDocument();

    for (const phaseId of ["plan", "tools", "fusion", "synthesis", "validation"]) {
      expect(screen.getByTestId(`phase-${phaseId}`)).toHaveAttribute("data-status", "completed");
    }
    expect(window.localStorage.length).toBe(0);
  });

  it("aborts in-flight SSE stream when Cancel stream is clicked", async () => {
    let capturedSignal: AbortSignal | undefined;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/research/stream")) {
        capturedSignal = init?.signal ?? undefined;
        return new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        });
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { user } = await renderAuthenticatedResearchPage();

    await user.type(screen.getByLabelText(/Research question/i), "Long running query");
    await user.click(screen.getByRole("button", { name: /Run research/i }));

    const cancelButton = await screen.findByRole("button", { name: /Cancel stream/i });
    await user.click(cancelButton);

    expect(await screen.findByTestId("research-cancelled-banner")).toBeInTheDocument();
    expect(capturedSignal?.aborted).toBe(true);
    expect(screen.getByTestId("phase-plan")).toHaveAttribute("data-status", "cancelled");
    // Submit button is re-enabled after cancellation.
    expect(screen.getByRole("button", { name: /Run research/i })).toBeEnabled();
  });

  it("displays structured error alert with code and run_id on mid-stream error event", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/research/stream")) {
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(
              encodeSse({
                event_id: "e1",
                run_id: "run-err-42",
                timestamp: "2026-12-28T00:00:00Z",
                event_type: "run_started",
                node: "orchestrator",
                duration_ms: 0,
                status: "ok",
                details: {},
                data: null,
              }),
            );
            controller.enqueue(
              encodeSse({
                event_id: "e2",
                run_id: "run-err-42",
                timestamp: "2026-12-28T00:00:01Z",
                event_type: "error",
                node: "orchestrator",
                duration_ms: 10,
                status: "error",
                details: { code: "budget_exceeded", message: "Max token budget exceeded." },
                data: {
                  error: {
                    code: "budget_exceeded",
                    message: "Max token budget exceeded.",
                    run_id: "run-err-42",
                  },
                },
              }),
            );
            controller.close();
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { user } = await renderAuthenticatedResearchPage();

    await user.type(screen.getByLabelText(/Research question/i), "Trigger budget failure");
    await user.click(screen.getByRole("button", { name: /Run research/i }));

    const errorBanner = await screen.findByTestId("research-error-banner");
    expect(errorBanner).toHaveTextContent("budget_exceeded");
    expect(errorBanner).toHaveTextContent("Max token budget exceeded.");
    expect(errorBanner).toHaveTextContent("run-err-42");
    expect(screen.getByTestId("phase-plan")).toHaveAttribute("data-status", "error");
  });

  it("sends depth='deep' to /research/stream, tracks Round 2 progress, and renders sub-questions", async () => {
    let capturedBody: Record<string, unknown> | null = null;
    const queryText = "Compare Q4 revenue with retention policy";
    const finalResponse: ResearchResponse = {
      ...makeFinalResponse("run-deep-1", queryText),
      depth: "deep",
      rounds_executed: 2,
      plan: {
        ...makeFinalResponse("run-deep-1", queryText).plan,
        sub_questions: [
          "What was Q4 Enterprise Cloud revenue?",
          "What retention SLA applies to analytics logs?",
        ],
      },
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/research/stream")) {
        capturedBody = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        const stream = new ReadableStream<Uint8Array>({
          start(controller) {
            controller.enqueue(
              encodeSse({
                event_id: "d1",
                run_id: "run-deep-1",
                timestamp: "2026-12-28T00:00:00Z",
                event_type: "run_started",
                node: "orchestrator",
                duration_ms: 0,
                status: "ok",
                details: { depth: "deep" },
                data: null,
              }),
            );
            controller.enqueue(
              encodeSse({
                event_id: "d2",
                run_id: "run-deep-1",
                timestamp: "2026-12-28T00:00:01Z",
                event_type: "router_planned",
                node: "router",
                duration_ms: 20,
                status: "ok",
                details: { round: 1, tool_count: 1 },
                data: {
                  plan: {
                    query: queryText,
                    tools: ["sql_query"],
                    sub_queries: { sql_query: "Q4 revenue" },
                    sub_questions: ["What was Q4 Enterprise Cloud revenue?"],
                    reasoning: "Round 1 SQL.",
                  },
                },
              }),
            );
            controller.enqueue(
              encodeSse({
                event_id: "d3",
                run_id: "run-deep-1",
                timestamp: "2026-12-28T00:00:02Z",
                event_type: "deep_round_planned",
                node: "plan_followup",
                duration_ms: 15,
                status: "ok",
                details: { round: 2, tool_count: 1 },
                data: {
                  round: 2,
                  plan: {
                    query: queryText,
                    tools: ["rag"],
                    sub_queries: { rag: "retention SLA" },
                    sub_questions: ["What retention SLA applies to analytics logs?"],
                    reasoning: "Round 2 RAG gap follow-up.",
                  },
                  merged_plan: finalResponse.plan,
                },
              }),
            );
            controller.enqueue(
              encodeSse({
                event_id: "d4",
                run_id: "run-deep-1",
                timestamp: "2026-12-28T00:00:03Z",
                event_type: "run_completed",
                node: "orchestrator",
                duration_ms: 210,
                status: "ok",
                details: { depth: "deep", rounds_executed: 2 },
                data: { result: finalResponse },
              }),
            );
            controller.close();
          },
        });
        return new Response(stream, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const { user } = await renderAuthenticatedResearchPage();

    await user.click(screen.getByRole("radio", { name: /Deep/i }));
    await user.type(screen.getByLabelText(/Research question/i), queryText);
    await user.click(screen.getByRole("button", { name: /Run research/i }));

    expect(await screen.findByTestId("research-result-summary")).toBeInTheDocument();
    expect(capturedBody).toMatchObject({ query: queryText, depth: "deep" });
    expect(screen.getByTestId("stepper-round-badge")).toHaveTextContent("Deep · Round 2");

    await user.click(screen.getByRole("tab", { name: /^Plan/i }));
    const subQuestions = screen.getByTestId("plan-sub-questions");
    expect(subQuestions).toHaveTextContent("What was Q4 Enterprise Cloud revenue?");
    expect(subQuestions).toHaveTextContent("What retention SLA applies to analytics logs?");
  });
});
