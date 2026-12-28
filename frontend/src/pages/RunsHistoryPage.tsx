import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { ApiClientError, type StoredRunSummary } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { formatDurationCompact } from "../research/auditMetrics";
import { formatRunTimestamp } from "../research/runComparison";

const PAGE_SIZE_OPTIONS = [10, 20, 50] as const;

export function RunsHistoryPage() {
  const { apiClient, session } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  const initialCompareId = searchParams.get("compareWith")?.trim() ?? "";

  const [searchInput, setSearchInput] = useState("");
  const [appliedSearch, setAppliedSearch] = useState("");
  const [tenantInput, setTenantInput] = useState("");
  const [appliedTenant, setAppliedTenant] = useState("");
  const [limit, setLimit] = useState<number>(10);
  const [offset, setOffset] = useState<number>(0);

  const [selectedRunIds, setSelectedRunIds] = useState<string[]>(() =>
    initialCompareId ? [initialCompareId] : [],
  );
  const [pendingDeleteId, setPendingDeleteId] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const isAdmin = session?.role === "admin";

  const runsQuery = useQuery({
    queryKey: [
      "runs",
      {
        limit,
        offset,
        search: appliedSearch,
        tenantId: isAdmin ? appliedTenant : "",
      },
    ],
    queryFn: () =>
      apiClient.listRuns({
        limit,
        offset,
        search: appliedSearch || undefined,
        tenantId: isAdmin && appliedTenant ? appliedTenant : undefined,
      }),
  });

  const deleteMutation = useMutation({
    mutationFn: (runId: string) => apiClient.deleteRun(runId),
    onSuccess: (_data, deletedRunId) => {
      setPendingDeleteId(null);
      setActionError(null);
      setStatusNotice(`Deleted run ${deletedRunId}.`);
      setSelectedRunIds((prev) => prev.filter((id) => id !== deletedRunId));

      const currentItems = runsQuery.data?.items ?? [];
      if (currentItems.length === 1 && offset > 0) {
        setOffset(Math.max(0, offset - limit));
      }
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      void queryClient.removeQueries({ queryKey: ["run", deletedRunId] });
    },
    onError: (err: unknown) => {
      setPendingDeleteId(null);
      setStatusNotice(null);
      if (err instanceof ApiClientError) {
        setActionError(`${err.message}${err.runId ? ` (ref: ${err.runId})` : ""}`);
      } else {
        setActionError("Unable to delete research run.");
      }
    },
  });

  function handleSearchSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    setAppliedSearch(searchInput.trim());
    if (isAdmin) {
      setAppliedTenant(tenantInput.trim());
    }
  }

  function handleClearFilters() {
    setSearchInput("");
    setAppliedSearch("");
    setTenantInput("");
    setAppliedTenant("");
    setOffset(0);
  }

  function handleToggleSelect(runId: string) {
    setSelectedRunIds((prev) => {
      if (prev.includes(runId)) {
        return prev.filter((id) => id !== runId);
      }
      if (prev.length >= 2) {
        return prev;
      }
      return [...prev, runId];
    });
  }

  function handleCompareSelected() {
    const [first, second] = selectedRunIds;
    if (!first || !second) {
      return;
    }
    navigate(`/runs/compare?a=${encodeURIComponent(first)}&b=${encodeURIComponent(second)}`);
  }

  const items: StoredRunSummary[] = runsQuery.data?.items ?? [];
  const total = runsQuery.data?.total ?? 0;
  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + items.length, total);
  const hasPrevious = offset > 0;
  const hasNext = offset + limit < total;
  const hasActiveFilters = Boolean(appliedSearch || (isAdmin && appliedTenant));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Run History</h1>
          <p className="mt-1 text-sm text-slate-600">
            Search, inspect, delete, and compare persisted multi-source research runs scoped to your
            tenant.
          </p>
        </div>
        <Link
          to="/research"
          className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2"
        >
          New live research
        </Link>
      </div>

      <form
        onSubmit={handleSearchSubmit}
        className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"
      >
        <div className="flex flex-wrap items-end gap-3">
          <div className="min-w-[220px] flex-1">
            <label
              htmlFor="runs-search"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Search queries
            </label>
            <input
              id="runs-search"
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Filter runs by question text..."
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            />
          </div>

          {isAdmin && (
            <div className="w-full sm:w-48">
              <label
                htmlFor="runs-tenant-filter"
                className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
              >
                Tenant filter
              </label>
              <input
                id="runs-tenant-filter"
                type="text"
                value={tenantInput}
                onChange={(e) => setTenantInput(e.target.value)}
                placeholder="All tenants"
                className="mt-1.5 w-full rounded-xl border border-slate-300 bg-slate-50/50 px-3 py-2 text-sm text-slate-900 placeholder-slate-400 focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
              />
            </div>
          )}

          <div className="w-32">
            <label
              htmlFor="runs-page-size"
              className="block text-xs font-semibold uppercase tracking-wide text-slate-500"
            >
              Per page
            </label>
            <select
              id="runs-page-size"
              value={limit}
              onChange={(e) => {
                setLimit(Number(e.target.value));
                setOffset(0);
              }}
              className="mt-1.5 w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/20"
            >
              {PAGE_SIZE_OPTIONS.map((size) => (
                <option key={size} value={size}>
                  {size} runs
                </option>
              ))}
            </select>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="submit"
              className="rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              Search
            </button>
            {(hasActiveFilters || searchInput || tenantInput) && (
              <button
                type="button"
                onClick={handleClearFilters}
                className="rounded-xl border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
              >
                Clear
              </button>
            )}
          </div>
        </div>
      </form>

      {selectedRunIds.length > 0 && (
        <div
          data-testid="compare-selection-bar"
          className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-indigo-200 bg-indigo-50/80 px-4 py-3 text-sm text-indigo-950"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-semibold">Compare selection ({selectedRunIds.length} / 2):</span>
            {selectedRunIds.map((id, idx) => (
              <span
                key={id}
                className="inline-flex items-center gap-1.5 rounded-full bg-white px-2.5 py-0.5 font-mono text-xs text-indigo-900 shadow-sm"
              >
                <span>{idx === 0 ? "A:" : "B:"}</span>
                <span>{id}</span>
                <button
                  type="button"
                  aria-label={`Remove ${id} from comparison`}
                  onClick={() => handleToggleSelect(id)}
                  className="text-slate-400 hover:text-rose-600"
                >
                  ×
                </button>
              </span>
            ))}
            {selectedRunIds.length === 1 && (
              <span className="text-xs text-indigo-700">
                Select one more run to compare side by side.
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setSelectedRunIds([])}
              className="rounded-lg border border-indigo-200 bg-white px-3 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100"
            >
              Clear selection
            </button>
            <button
              type="button"
              disabled={selectedRunIds.length !== 2}
              onClick={handleCompareSelected}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Compare runs
            </button>
          </div>
        </div>
      )}

      {statusNotice && (
        <div
          role="status"
          data-testid="runs-status-banner"
          className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-medium text-emerald-900"
        >
          {statusNotice}
        </div>
      )}

      {actionError && (
        <div
          role="alert"
          data-testid="runs-action-error"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-900"
        >
          {actionError}
        </div>
      )}

      <section
        aria-label="Persisted research runs"
        className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm"
      >
        {runsQuery.isLoading ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading run history...</div>
        ) : runsQuery.isError ? (
          <div
            role="alert"
            className="flex flex-wrap items-center justify-between gap-3 p-6 text-sm text-rose-800"
          >
            <span>
              {runsQuery.error instanceof ApiClientError
                ? runsQuery.error.message
                : "Failed to load research run history."}
            </span>
            <button
              type="button"
              onClick={() => {
                void runsQuery.refetch();
              }}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
            >
              Retry
            </button>
          </div>
        ) : items.length === 0 ? (
          <div data-testid="runs-empty-state" className="p-8 text-center">
            <p className="text-sm font-semibold text-slate-900">
              {offset > 0
                ? "No runs on this page"
                : hasActiveFilters
                  ? "No runs match your filters"
                  : "No research runs stored yet"}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              {offset > 0
                ? "Return to the previous page to view available runs."
                : hasActiveFilters
                  ? "Try broadening your search query or clearing active filters."
                  : "Execute a live research query to populate persisted history."}
            </p>
            {offset > 0 ? (
              <button
                type="button"
                onClick={() => setOffset(Math.max(0, offset - limit))}
                className="mt-4 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Previous
              </button>
            ) : hasActiveFilters ? (
              <button
                type="button"
                onClick={handleClearFilters}
                className="mt-4 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                Reset filters
              </button>
            ) : (
              <Link
                to="/research"
                className="mt-4 inline-block rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
              >
                Start a research run
              </Link>
            )}
          </div>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-sm">
                <thead className="bg-slate-50 text-left text-xs font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th scope="col" className="w-12 px-4 py-3">
                      <span className="sr-only">Compare</span>
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Query &amp; Run ID
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Status
                    </th>
                    <th scope="col" className="px-4 py-3">
                      Tenant
                    </th>
                    <th scope="col" className="px-4 py-3 text-right">
                      Tokens
                    </th>
                    <th scope="col" className="px-4 py-3 text-right">
                      Duration
                    </th>
                    <th scope="col" className="px-4 py-3 text-right">
                      Actions
                    </th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {items.map((run) => {
                    const isSelected = selectedRunIds.includes(run.run_id);
                    const selectionDisabled = !isSelected && selectedRunIds.length >= 2;
                    const isConfirmingDelete = pendingDeleteId === run.run_id;
                    const isDeletingThis =
                      deleteMutation.isPending && deleteMutation.variables === run.run_id;

                    return (
                      <tr
                        key={run.run_id}
                        data-testid={`run-row-${run.run_id}`}
                        className={isSelected ? "bg-indigo-50/40" : "hover:bg-slate-50/70"}
                      >
                        <td className="px-4 py-3.5 align-top">
                          <input
                            type="checkbox"
                            aria-label={`Select run ${run.run_id} for comparison`}
                            checked={isSelected}
                            disabled={selectionDisabled}
                            onChange={() => handleToggleSelect(run.run_id)}
                            className="mt-1 h-4 w-4 rounded border-slate-300 text-indigo-600 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"
                          />
                        </td>
                        <td className="max-w-md px-4 py-3.5 align-top">
                          <Link
                            to={`/runs/${encodeURIComponent(run.run_id)}`}
                            className="line-clamp-2 font-medium text-slate-900 hover:text-indigo-700"
                          >
                            {run.query}
                          </Link>
                          <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                            <span className="font-mono">{run.run_id}</span>
                            <span>·</span>
                            <span>{formatRunTimestamp(run.created_at)}</span>
                          </div>
                        </td>
                        <td className="px-4 py-3.5 align-top">
                          <div className="flex flex-col items-start gap-1">
                            <span
                              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                run.status === "ok"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              {run.status}
                            </span>
                            <span className="text-[11px] text-slate-500">
                              {run.citations_valid ? "Citations ok" : "Citation warning"}
                            </span>
                          </div>
                        </td>
                        <td className="px-4 py-3.5 align-top">
                          <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                            {run.tenant_id ?? "unscoped"}
                          </span>
                        </td>
                        <td className="px-4 py-3.5 text-right align-top font-mono text-xs text-slate-800">
                          {run.total_tokens.toLocaleString()}
                        </td>
                        <td className="px-4 py-3.5 text-right align-top font-mono text-xs text-slate-700">
                          {formatDurationCompact(run.total_duration_ms)}
                        </td>
                        <td className="px-4 py-3.5 text-right align-top">
                          <div className="inline-flex items-center justify-end gap-2">
                            <Link
                              to={`/runs/${encodeURIComponent(run.run_id)}`}
                              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 transition hover:bg-slate-100"
                            >
                              Inspect
                            </Link>
                            {isConfirmingDelete ? (
                              <>
                                <button
                                  type="button"
                                  disabled={isDeletingThis}
                                  onClick={() => deleteMutation.mutate(run.run_id)}
                                  className="rounded-lg bg-rose-600 px-2.5 py-1 text-xs font-semibold text-white transition hover:bg-rose-500 disabled:opacity-60"
                                >
                                  {isDeletingThis ? "Deleting..." : "Confirm"}
                                </button>
                                <button
                                  type="button"
                                  disabled={isDeletingThis}
                                  onClick={() => setPendingDeleteId(null)}
                                  className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs font-medium text-slate-600 hover:bg-slate-100"
                                >
                                  Cancel
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                aria-label={`Delete run ${run.run_id}`}
                                onClick={() => {
                                  setActionError(null);
                                  setPendingDeleteId(run.run_id);
                                }}
                                className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1 text-xs font-semibold text-rose-700 transition hover:bg-rose-100"
                              >
                                Delete
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50/70 px-4 py-3 text-xs text-slate-600">
              <p data-testid="runs-pagination-summary">
                Showing <span className="font-semibold text-slate-900">{pageStart}</span> to{" "}
                <span className="font-semibold text-slate-900">{pageEnd}</span> of{" "}
                <span className="font-semibold text-slate-900">{total}</span> runs
              </p>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={!hasPrevious}
                  onClick={() => setOffset(Math.max(0, offset - limit))}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-semibold text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Previous
                </button>
                <button
                  type="button"
                  disabled={!hasNext}
                  onClick={() => setOffset(offset + limit)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-semibold text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next
                </button>
              </div>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
