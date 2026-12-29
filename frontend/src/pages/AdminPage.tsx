import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";

import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import {
  extractCredentialsFlags,
  formatConfigValue,
  parsePrometheusMetrics,
  readNumericConfig,
  summarizeTenantBudgetUsage,
} from "../research/adminMetrics";
import { formatDurationCompact } from "../research/auditMetrics";
import { getSourceLabel } from "../research/researchStreamState";
import { formatUsd } from "../research/runComparison";

const PROVIDER_CONFIG_KEYS = [
  "llm_provider",
  "llm_model",
  "web_search_provider",
  "retriever_backend",
  "embeddings_provider",
  "embeddings_model",
  "rag_rrf_k",
  "rag_rerank_enabled",
  "confluence_enabled",
  "router_fallback_enabled",
  "run_store_backend",
] as const;

const BUDGET_CONFIG_KEYS = [
  "max_agent_steps",
  "max_tools_per_query",
  "deep_research_max_rounds",
  "max_tokens_budget",
  "synthesis_max_tokens",
  "llm_timeout_seconds",
  "tool_timeout_seconds",
  "rate_limit_requests_per_window",
  "rate_limit_window_seconds",
  "run_retention_days",
] as const;

const OBSERVABILITY_CONFIG_KEYS = [
  "otel_enabled",
  "otel_service_name",
  "langsmith_tracing",
  "metrics_auth_required",
  "audit_sink_backend",
  "audit_retention_days",
  "log_level",
  "cors_allowed_origins",
  "max_request_body_bytes",
  "max_document_upload_bytes",
] as const;

function ConfigGroupCard({
  title,
  keys,
  config,
}: {
  title: string;
  keys: readonly string[];
  config: Record<string, unknown>;
}) {
  const presentKeys = keys.filter((key) => key in config);
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-4">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      <dl className="mt-3 space-y-2 text-xs">
        {presentKeys.map((key) => (
          <div key={key} className="flex items-baseline justify-between gap-3">
            <dt className="font-mono text-slate-600">{key}</dt>
            <dd className="text-right font-mono font-semibold text-slate-900">
              {formatConfigValue(config[key])}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

export function AdminPage() {
  const { apiClient, session } = useAuth();
  const [showRawConfig, setShowRawConfig] = useState(false);
  const [showRawMetrics, setShowRawMetrics] = useState(false);

  const isExplicitNonAdmin = session?.role === "user";

  const configQuery = useQuery({
    queryKey: ["admin", "config"],
    queryFn: () => apiClient.getAdminConfig(),
    enabled: !isExplicitNonAdmin,
    retry: false,
  });

  const isForbidden =
    isExplicitNonAdmin ||
    (configQuery.isError &&
      configQuery.error instanceof ApiClientError &&
      configQuery.error.status === 403);

  const isAuthorizedAdmin = !isExplicitNonAdmin && configQuery.isSuccess;

  const healthQuery = useQuery({
    queryKey: ["admin", "health"],
    queryFn: () => apiClient.getHealth(),
    enabled: isAuthorizedAdmin,
  });

  const readyQuery = useQuery({
    queryKey: ["admin", "ready"],
    queryFn: () => apiClient.getReady(),
    enabled: isAuthorizedAdmin,
  });

  const runsQuery = useQuery({
    queryKey: ["admin", "runs-usage"],
    queryFn: () => apiClient.listRuns({ limit: 100, offset: 0 }),
    enabled: isAuthorizedAdmin,
  });

  const metricsQuery = useQuery({
    queryKey: ["admin", "metrics"],
    queryFn: () => apiClient.getMetrics(),
    enabled: isAuthorizedAdmin,
  });

  const configObj = useMemo(() => configQuery.data?.config ?? {}, [configQuery.data?.config]);
  const maxTokensBudget = useMemo(
    () => readNumericConfig(configObj, "max_tokens_budget"),
    [configObj],
  );
  const maxAgentSteps = useMemo(() => readNumericConfig(configObj, "max_agent_steps"), [configObj]);
  const maxToolsPerQuery = useMemo(
    () => readNumericConfig(configObj, "max_tools_per_query"),
    [configObj],
  );
  const credentialFlags = useMemo(() => extractCredentialsFlags(configObj), [configObj]);

  const tenantUsage = useMemo(
    () => summarizeTenantBudgetUsage(runsQuery.data?.items ?? [], maxTokensBudget),
    [runsQuery.data?.items, maxTokensBudget],
  );

  const parsedMetrics = useMemo(
    () => (metricsQuery.data ? parsePrometheusMetrics(metricsQuery.data) : null),
    [metricsQuery.data],
  );

  function handleRefreshAll() {
    void configQuery.refetch();
    void healthQuery.refetch();
    void readyQuery.refetch();
    void runsQuery.refetch();
    void metricsQuery.refetch();
  }

  if (isForbidden) {
    return (
      <section
        role="alert"
        data-testid="admin-access-denied"
        className="mx-auto max-w-2xl rounded-2xl border border-amber-200 bg-amber-50 p-6 text-amber-950 shadow-sm"
      >
        <div className="flex items-center gap-2">
          <span className="rounded-full bg-amber-200 px-2.5 py-0.5 text-xs font-bold uppercase text-amber-900">
            403 Forbidden
          </span>
          <h1 className="text-lg font-semibold">Admin access required</h1>
        </div>
        <p className="mt-2 text-sm text-amber-900">
          This console exposes redacted runtime configuration, cross-tenant budget utilization, and
          operational telemetry. Sign in with an <code className="font-mono">admin</code> role
          credential to access <code className="font-mono">/admin/config</code>.
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Link
            to="/"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
          >
            Back to Workspace
          </Link>
          <Link
            to="/research"
            className="rounded-lg border border-amber-300 bg-white px-4 py-2 text-xs font-semibold text-amber-900 hover:bg-amber-100"
          >
            Open Live Research
          </Link>
        </div>
      </section>
    );
  }

  if (configQuery.isLoading) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Verifying administrator access and loading configuration...
      </div>
    );
  }

  if (configQuery.isError) {
    return (
      <div
        role="alert"
        data-testid="admin-load-error"
        className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-900"
      >
        <p className="font-semibold">Unable to load admin configuration</p>
        <p className="mt-1 text-xs text-rose-800">
          {configQuery.error instanceof ApiClientError
            ? configQuery.error.message
            : "Failed to reach /admin/config."}
        </p>
        <button
          type="button"
          onClick={() => {
            void configQuery.refetch();
          }}
          className="mt-3 rounded-lg border border-rose-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
        >
          Retry
        </button>
      </div>
    );
  }

  const totalCitationChecks =
    (parsedMetrics?.citationValidCount ?? 0) + (parsedMetrics?.citationInvalidCount ?? 0);
  const citationValidRate =
    totalCitationChecks > 0
      ? Math.round(((parsedMetrics?.citationValidCount ?? 0) / totalCitationChecks) * 100)
      : null;

  return (
    <div data-testid="admin-console" className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-2xl font-semibold text-slate-900">Admin Console</h1>
            <span className="rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
              v{configQuery.data?.version}
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-600">
            Redacted runtime configuration, dependency health probes, per-tenant budget utilization,
            and live Prometheus telemetry.
          </p>
        </div>
        <button
          type="button"
          onClick={handleRefreshAll}
          className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
        >
          Refresh telemetry
        </button>
      </div>

      {/* 1. Health & Readiness */}
      <section
        aria-label="System health and readiness"
        data-testid="admin-health-section"
        className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Health &amp; Readiness</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Live probe results from <code className="font-mono">GET /health</code> and{" "}
              <code className="font-mono">GET /ready</code>.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {healthQuery.isSuccess && (
              <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-semibold text-emerald-800">
                /health: {healthQuery.data.status}
              </span>
            )}
            {readyQuery.isSuccess && (
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                  readyQuery.data.status === "ready"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-rose-100 text-rose-800"
                }`}
              >
                /ready: {readyQuery.data.status}
              </span>
            )}
          </div>
        </div>

        <div className="mt-4 grid gap-3 sm:grid-cols-3">
          {readyQuery.isLoading ? (
            <p className="text-xs text-slate-500 sm:col-span-3">Checking dependencies...</p>
          ) : readyQuery.isError ? (
            <p role="alert" className="text-xs text-rose-700 sm:col-span-3">
              Unable to query /ready dependency status.
            </p>
          ) : readyQuery.data ? (
            Object.entries(readyQuery.data.checks).map(([name, check]) => (
              <div
                key={name}
                data-testid={`admin-ready-check-${name}`}
                className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                    {name}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-semibold ${
                      check.status === "ok"
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-rose-100 text-rose-800"
                    }`}
                  >
                    {check.status}
                  </span>
                </div>
                {check.detail && <p className="mt-1.5 text-xs text-slate-600">{check.detail}</p>}
              </div>
            ))
          ) : null}
        </div>
      </section>

      {/* 2. Per-Tenant Budget & Usage */}
      <section
        aria-label="Per-tenant budget consumption"
        data-testid="admin-tenant-usage-section"
        className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Tenant Budget &amp; Run Consumption
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Aggregated from persisted run history against active BudgetGuard ceilings
              {maxTokensBudget ? ` (${maxTokensBudget.toLocaleString()} tok/run` : ""}
              {maxAgentSteps ? `, ${maxAgentSteps} steps` : ""}
              {maxToolsPerQuery ? `, ${maxToolsPerQuery} tools` : ""}
              {maxTokensBudget ? ")" : ""}.
            </p>
          </div>
          {runsQuery.isSuccess && (
            <span className="rounded-full bg-slate-100 px-2.5 py-0.5 font-mono text-xs text-slate-600">
              {runsQuery.data.items?.length ?? 0} / {runsQuery.data.total} runs analyzed
            </span>
          )}
        </div>

        {runsQuery.isLoading ? (
          <p className="mt-4 text-xs text-slate-500">Aggregating per-tenant usage...</p>
        ) : runsQuery.isError ? (
          <p role="alert" className="mt-4 text-xs text-rose-700">
            Unable to load run history for tenant budget aggregation.
          </p>
        ) : tenantUsage.length === 0 ? (
          <p className="mt-4 rounded-xl border border-dashed border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
            No persisted research runs recorded yet.
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto rounded-xl border border-slate-200">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                <tr>
                  <th scope="col" className="px-4 py-3">
                    Tenant
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Runs
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Total Tokens
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Avg / Run
                  </th>
                  <th scope="col" className="px-4 py-3">
                    Peak vs Token Ceiling
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Avg Latency
                  </th>
                  <th scope="col" className="px-4 py-3 text-right">
                    Valid Citations
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {tenantUsage.map((row) => {
                  const pct = row.peakBudgetPercent ?? 0;
                  const barWidth = Math.min(100, Math.max(pct, row.peakRunTokens > 0 ? 4 : 0));
                  const barColor =
                    pct >= 85 ? "bg-rose-500" : pct >= 60 ? "bg-amber-500" : "bg-indigo-600";
                  return (
                    <tr
                      key={row.tenantId}
                      data-testid={`tenant-usage-row-${row.tenantId}`}
                      className="hover:bg-slate-50/70"
                    >
                      <th
                        scope="row"
                        className="px-4 py-3 font-mono text-xs font-semibold text-slate-900"
                      >
                        {row.tenantId}
                      </th>
                      <td className="px-4 py-3 text-right text-xs text-slate-700">
                        <span className="font-mono font-semibold">{row.runCount}</span>
                        {row.warningCount > 0 && (
                          <span className="ml-1.5 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                            {row.warningCount} warn
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-slate-900">
                        {row.totalTokens.toLocaleString()}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-slate-600">
                        {row.avgTokensPerRun.toLocaleString()}
                      </td>
                      <td className="min-w-[180px] px-4 py-3">
                        <div className="flex items-center justify-between gap-2 font-mono text-[11px] text-slate-600">
                          <span>{row.peakRunTokens.toLocaleString()} tok</span>
                          {row.peakBudgetPercent !== null && <span>{row.peakBudgetPercent}%</span>}
                        </div>
                        <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-slate-200">
                          <div
                            className={`h-full rounded-full ${barColor}`}
                            style={{ width: `${barWidth}%` }}
                          />
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-slate-700">
                        {formatDurationCompact(row.avgDurationMs)}
                      </td>
                      <td className="px-4 py-3 text-right font-mono text-xs text-slate-700">
                        {row.validCitationsCount} / {row.runCount}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* 3. Prometheus Basic Metrics */}
      <section
        aria-label="Runtime Prometheus metrics"
        data-testid="admin-metrics-section"
        className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">Operational Metrics</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              In-process counters and latency histograms parsed from{" "}
              <code className="font-mono">GET /metrics</code>.
            </p>
          </div>
          {metricsQuery.isSuccess && (
            <button
              type="button"
              onClick={() => setShowRawMetrics((prev) => !prev)}
              aria-expanded={showRawMetrics}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              {showRawMetrics ? "Hide raw Prometheus" : "View raw Prometheus"}
            </button>
          )}
        </div>

        {metricsQuery.isLoading ? (
          <p className="mt-4 text-xs text-slate-500">Loading /metrics...</p>
        ) : metricsQuery.isError ? (
          <p role="alert" className="mt-4 text-xs text-rose-700">
            Unable to load Prometheus metrics from /metrics.
          </p>
        ) : parsedMetrics ? (
          <div className="mt-4 space-y-5">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="text-xs text-slate-500">Runs recorded</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-900">
                  {parsedMetrics.totalRuns}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  Avg:{" "}
                  {parsedMetrics.avgRunDurationMs !== null
                    ? formatDurationCompact(parsedMetrics.avgRunDurationMs)
                    : "n/a"}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="text-xs text-slate-500">Total tokens</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-900">
                  {parsedMetrics.totalTokens.toLocaleString()}
                </p>
                <p className="mt-0.5 font-mono text-[11px] text-slate-500">
                  in {parsedMetrics.inputTokens.toLocaleString()} · out{" "}
                  {parsedMetrics.outputTokens.toLocaleString()}
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="text-xs text-slate-500">Estimated LLM cost</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-900">
                  {formatUsd(parsedMetrics.estimatedCostUsd)}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500">Cumulative since startup</p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="text-xs text-slate-500">Citation pass rate</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-900">
                  {citationValidRate !== null ? `${citationValidRate}%` : "n/a"}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  {parsedMetrics.citationValidCount} ok · {parsedMetrics.citationInvalidCount}{" "}
                  invalid
                </p>
              </div>
              <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="text-xs text-slate-500">Operational errors</p>
                <p className="mt-1 font-mono text-xl font-semibold text-slate-900">
                  {parsedMetrics.totalErrors}
                </p>
                <p className="mt-0.5 text-[11px] text-slate-500">
                  {Object.keys(parsedMetrics.errorsBySource).length > 0
                    ? Object.entries(parsedMetrics.errorsBySource)
                        .map(([src, count]) => `${src}:${count}`)
                        .join(" · ")
                    : "None recorded"}
                </p>
              </div>
            </div>

            {parsedMetrics.tools.length > 0 && (
              <div>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Tool invocation breakdown
                </h3>
                <div className="mt-2 overflow-x-auto rounded-xl border border-slate-200">
                  <table className="min-w-full divide-y divide-slate-200 text-xs">
                    <thead className="bg-slate-50 text-left font-semibold uppercase tracking-wide text-slate-500">
                      <tr>
                        <th scope="col" className="px-4 py-2.5">
                          Tool
                        </th>
                        <th scope="col" className="px-4 py-2.5 text-right">
                          Total Calls
                        </th>
                        <th scope="col" className="px-4 py-2.5 text-right">
                          OK
                        </th>
                        <th scope="col" className="px-4 py-2.5 text-right">
                          Warning
                        </th>
                        <th scope="col" className="px-4 py-2.5 text-right">
                          Error
                        </th>
                        <th scope="col" className="px-4 py-2.5 text-right">
                          Avg Latency
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {parsedMetrics.tools.map((row) => (
                        <tr key={row.tool} data-testid={`metric-tool-row-${row.tool}`}>
                          <th scope="row" className="px-4 py-2.5 font-medium text-slate-900">
                            {getSourceLabel(row.tool)}{" "}
                            <span className="font-mono text-slate-500">({row.tool})</span>
                          </th>
                          <td className="px-4 py-2.5 text-right font-mono font-semibold text-slate-900">
                            {row.totalCalls}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-emerald-700">
                            {row.okCalls}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-amber-700">
                            {row.warningCalls}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-rose-700">
                            {row.errorCalls}
                          </td>
                          <td className="px-4 py-2.5 text-right font-mono text-slate-700">
                            {row.avgDurationMs !== null
                              ? formatDurationCompact(row.avgDurationMs)
                              : "n/a"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {showRawMetrics && metricsQuery.data && (
              <pre
                data-testid="raw-prometheus-metrics"
                className="max-h-72 overflow-auto rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100"
              >
                <code>{metricsQuery.data}</code>
              </pre>
            )}
          </div>
        ) : null}
      </section>

      {/* 4. Effective Redacted Configuration */}
      <section
        aria-label="Effective redacted configuration"
        data-testid="admin-config-section"
        className="space-y-4 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Effective Configuration (Redacted)
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Snapshot from <code className="font-mono">GET /admin/config</code>. Secret values are
              strictly redacted to boolean presence flags server-side.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowRawConfig((prev) => !prev)}
            aria-expanded={showRawConfig}
            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
          >
            {showRawConfig ? "Hide raw JSON" : "View raw JSON"}
          </button>
        </div>

        <div className="grid gap-4 lg:grid-cols-3">
          <ConfigGroupCard
            title="Providers & Retrieval"
            keys={PROVIDER_CONFIG_KEYS}
            config={configObj}
          />
          <ConfigGroupCard
            title="Budgets & Guardrails"
            keys={BUDGET_CONFIG_KEYS}
            config={configObj}
          />
          <ConfigGroupCard
            title="Observability & Security"
            keys={OBSERVABILITY_CONFIG_KEYS}
            config={configObj}
          />
        </div>

        {credentialFlags.length > 0 && (
          <div className="border-t border-slate-100 pt-4">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Credentials presence (secrets never exposed)
            </h3>
            <div className="mt-2.5 grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
              {credentialFlags.map(({ name, configured }) => (
                <div
                  key={name}
                  data-testid={`credential-flag-${name}`}
                  className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50/70 px-3 py-2 text-xs"
                >
                  <span className="truncate font-mono text-slate-700" title={name}>
                    {name}
                  </span>
                  <span
                    className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      configured ? "bg-emerald-100 text-emerald-800" : "bg-slate-200 text-slate-600"
                    }`}
                  >
                    {configured ? "Set" : "Unset"}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}

        {showRawConfig && (
          <pre
            data-testid="raw-admin-config"
            className="max-h-72 overflow-auto rounded-xl bg-slate-900 p-4 font-mono text-xs leading-relaxed text-slate-100"
          >
            <code>{JSON.stringify(configQuery.data, null, 2)}</code>
          </pre>
        )}
      </section>
    </div>
  );
}
