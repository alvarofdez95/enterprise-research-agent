import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";

import { useAuth } from "../auth/useAuth";
import { usePreferences } from "../preferences/usePreferences";

export function WorkspaceHomePage() {
  const { apiClient, session } = useAuth();
  const { t } = usePreferences();

  const readyQuery = useQuery({
    queryKey: ["ready"],
    queryFn: () => apiClient.getReady(),
    retry: false,
  });

  const runsQuery = useQuery({
    queryKey: ["runs", { limit: 5, offset: 0 }],
    queryFn: () => apiClient.listRuns({ limit: 5, offset: 0 }),
  });

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h1 className="text-xl font-semibold text-slate-900">{t.workspaceTitle}</h1>
            <p className="mt-1 text-sm text-slate-600">
              Authenticated session active in memory
              {session?.subject ? ` for ${session.subject}` : ""}. OpenAPI-typed client connected.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {session?.role === "admin" && (
              <Link
                to="/admin"
                className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                {t.workspaceAdminConsole}
              </Link>
            )}
            <Link
              to="/documents"
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {t.workspaceDocumentsGdpr}
            </Link>
            <Link
              to="/research"
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2"
            >
              {t.workspaceNewResearch}
            </Link>
          </div>
        </div>

        <div className="mt-5 grid gap-4 sm:grid-cols-3">
          {readyQuery.isSuccess ? (
            Object.entries(readyQuery.data.checks).map(([name, check]) => (
              <div key={name} className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    {name}
                  </span>
                  <span
                    className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                      check.status === "ok"
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-rose-100 text-rose-800"
                    }`}
                  >
                    {check.status}
                  </span>
                </div>
                {check.detail && <p className="mt-1 text-xs text-slate-600">{check.detail}</p>}
              </div>
            ))
          ) : readyQuery.isError ? (
            <p className="text-sm text-rose-700 sm:col-span-3">
              Could not load readiness checks from /ready.
            </p>
          ) : (
            <p className="text-sm text-slate-500 sm:col-span-3">Loading backend readiness...</p>
          )}
        </div>
      </section>

      <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-900">{t.workspaceRecentRuns}</h2>
          <div className="flex items-center gap-3">
            {runsQuery.isSuccess && (
              <span className="text-xs text-slate-500">{runsQuery.data.total} stored</span>
            )}
            <Link
              to="/runs"
              className="text-xs font-semibold text-indigo-700 hover:text-indigo-500"
            >
              {t.workspaceViewAllRuns} &rarr;
            </Link>
          </div>
        </div>
        {runsQuery.isLoading ? (
          <p className="mt-3 text-sm text-slate-500">Loading recent runs...</p>
        ) : runsQuery.isError ? (
          <p className="mt-3 text-sm text-rose-700">Failed to load run history.</p>
        ) : runsQuery.data && runsQuery.data.items && runsQuery.data.items.length > 0 ? (
          <ul className="mt-3 divide-y divide-slate-100">
            {runsQuery.data.items.map((run) => (
              <li key={run.run_id} className="py-2.5 text-sm">
                <Link
                  to={`/runs/${encodeURIComponent(run.run_id)}`}
                  className="flex items-center justify-between gap-4 rounded-lg px-2 py-1 transition hover:bg-slate-50"
                >
                  <span className="truncate font-medium text-slate-800">{run.query}</span>
                  <span className="shrink-0 font-mono text-xs text-slate-500">{run.run_id}</span>
                </Link>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-3 text-sm text-slate-500">No research runs recorded yet.</p>
        )}
      </section>
    </div>
  );
}
