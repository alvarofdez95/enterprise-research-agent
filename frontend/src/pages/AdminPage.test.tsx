import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";

function makeFakeJwt(payload: Record<string, unknown>): string {
  const encode = (obj: Record<string, unknown>) =>
    btoa(JSON.stringify(obj)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.signature`;
}

async function renderSignedInAt(initialPath: string, token: string) {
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
  await user.type(tokenInput, token);
  await user.click(screen.getByRole("button", { name: /^Sign in$/i }));
  return { user };
}

describe("AdminPage role-gated console (U7)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("blocks non-admin JWT users client-side and hides Admin nav link without querying /admin/config", async () => {
    const requestedPaths: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      requestedPaths.push(url.pathname);
      if (url.pathname === "/health") {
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

    const userJwt = makeFakeJwt({ sub: "alice", tenant_id: "acme", role: "user" });
    await renderSignedInAt("/admin", userJwt);

    expect(await screen.findByTestId("admin-access-denied")).toHaveTextContent(
      /Admin access required/i,
    );
    expect(screen.queryByRole("link", { name: /^Admin$/i })).not.toBeInTheDocument();
    expect(requestedPaths).not.toContain("/admin/config");
  });

  it("renders 403 access denied when an opaque non-admin API key is rejected by /admin/config", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/admin/config") {
        return new Response(
          JSON.stringify({
            error: { code: "forbidden", message: "Admin role required.", run_id: "req-admin-403" },
          }),
          { status: 403, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    await renderSignedInAt("/admin", "era_regular_user_api_key");

    expect(await screen.findByTestId("admin-access-denied")).toHaveTextContent(/403 Forbidden/i);
  });

  it("displays health/ready checks, per-tenant budget consumption, Prometheus metrics, and redacted config for admin sessions", async () => {
    const sampleMetrics = [
      "# TYPE era_research_runs_total counter",
      'era_research_runs_total{status="ok"} 3',
      "# TYPE era_research_run_duration_seconds histogram",
      "era_research_run_duration_seconds_sum 0.600000",
      "era_research_run_duration_seconds_count 3",
      "# TYPE era_tokens_total counter",
      'era_tokens_total{model="claude-sonnet-4-6",provider="mock",type="input"} 3000',
      'era_tokens_total{model="claude-sonnet-4-6",provider="mock",type="output"} 1200',
      "# TYPE era_estimated_cost_usd_total counter",
      'era_estimated_cost_usd_total{model="claude-sonnet-4-6",provider="mock"} 0.027',
      "# TYPE era_citation_validations_total counter",
      'era_citation_validations_total{valid="true"} 3',
      "# TYPE era_tool_calls_total counter",
      'era_tool_calls_total{status="ok",tool="sql_query"} 3',
      'era_tool_calls_total{status="ok",tool="rag"} 2',
      "# TYPE era_tool_duration_seconds histogram",
      'era_tool_duration_seconds_sum{tool="sql_query"} 0.090000',
      'era_tool_duration_seconds_count{tool="sql_query"} 3',
    ].join("\n");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = new URL(input instanceof Request ? input.url : String(input));
      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/ready") {
        return new Response(
          JSON.stringify({
            status: "ready",
            version: "0.1.0",
            checks: {
              llm: { status: "ok", detail: "configured" },
              database: { status: "ok", detail: "reachable" },
              mcp: { status: "ok", detail: "reachable" },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname === "/admin/config") {
        return new Response(
          JSON.stringify({
            version: "0.1.0",
            config: {
              llm_provider: "mock",
              llm_model: "claude-sonnet-4-6",
              retriever_backend: "memory",
              embeddings_provider: "hash",
              max_agent_steps: 8,
              max_tools_per_query: 4,
              deep_research_max_rounds: 2,
              max_tokens_budget: 16000,
              otel_enabled: false,
              audit_sink_backend: "sqlite",
              credentials_configured: {
                anthropic_api_key: false,
                api_jwt_secret: true,
              },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname === "/runs") {
        return new Response(
          JSON.stringify({
            items: [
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
                tenant_id: "beta-corp",
                query: "Q2",
                status: "ok",
                total_tokens: 1600,
                steps_executed: 4,
                tool_calls_executed: 1,
                total_duration_ms: 150,
                citations_valid: true,
                error_count: 0,
                created_at: "2026-12-29T09:05:00Z",
              },
            ],
            total: 2,
            limit: 100,
            offset: 0,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname === "/metrics") {
        return new Response(sampleMetrics, {
          status: 200,
          headers: { "Content-Type": "text/plain; version=0.0.4; charset=utf-8" },
        });
      }
      return new Response(
        JSON.stringify({ error: { code: "not_found", message: "Not found", run_id: "r" } }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      );
    });

    const adminJwt = makeFakeJwt({ sub: "ops-admin", tenant_id: "acme", role: "admin" });
    const { user } = await renderSignedInAt("/admin", adminJwt);

    expect(await screen.findByTestId("admin-console")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /^Admin$/i })).toBeInTheDocument();

    // Health & readiness dependency cards render.
    expect(await screen.findByTestId("admin-ready-check-llm")).toHaveTextContent("configured");
    expect(screen.getByTestId("admin-ready-check-database")).toHaveTextContent("reachable");
    expect(screen.getByTestId("admin-ready-check-mcp")).toHaveTextContent("reachable");

    // Per-tenant budget consumption rows render with utilization %.
    const acmeRow = await screen.findByTestId("tenant-usage-row-acme");
    expect(acmeRow).toHaveTextContent("4,000");
    expect(acmeRow).toHaveTextContent("25%");
    expect(screen.getByTestId("tenant-usage-row-beta-corp")).toHaveTextContent("10%");

    // Prometheus metrics KPIs and per-tool breakdown render + raw toggle works.
    expect(await screen.findByTestId("metric-tool-row-sql_query")).toHaveTextContent("30 ms");
    expect(screen.getByTestId("admin-metrics-section")).toHaveTextContent("4,200");
    expect(screen.getByTestId("admin-metrics-section")).toHaveTextContent("$0.0270");
    await user.click(screen.getByRole("button", { name: /View raw Prometheus/i }));
    expect(screen.getByTestId("raw-prometheus-metrics")).toHaveTextContent(
      'era_research_runs_total{status="ok"} 3',
    );

    // Redacted config groups, boolean credential flags, and raw JSON toggle render.
    expect(screen.getByTestId("credential-flag-api_jwt_secret")).toHaveTextContent("Set");
    expect(screen.getByTestId("credential-flag-anthropic_api_key")).toHaveTextContent("Unset");
    await user.click(screen.getByRole("button", { name: /View raw JSON/i }));
    expect(screen.getByTestId("raw-admin-config")).toHaveTextContent(
      '"audit_sink_backend": "sqlite"',
    );
  });
});
