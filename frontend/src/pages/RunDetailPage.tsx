import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { ResearchResultsTabs } from "../components/ResearchResultsTabs";
import { formatDurationCompact } from "../research/auditMetrics";
import { formatRunTimestamp, formatUsd } from "../research/runComparison";

export function RunDetailPage() {
  const { runId } = useParams<{ runId: string }>();
  const { apiClient } = useAuth();
  const queryClient = useQueryClient();
  const navigate = useNavigate();

  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const decodedRunId = runId ?? "";

  const detailQuery = useQuery({
    queryKey: ["run", decodedRunId],
    queryFn: () => apiClient.getRunDetail(decodedRunId),
    enabled: Boolean(decodedRunId),
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => apiClient.deleteRun(id),
    onSuccess: (_data, id) => {
      void queryClient.invalidateQueries({ queryKey: ["runs"] });
      void queryClient.removeQueries({ queryKey: ["run", id] });
      navigate("/runs", { replace: true });
    },
    onError: (err: unknown) => {
      setConfirmingDelete(false);
      if (err instanceof ApiClientError) {
        setDeleteError(err.message);
      } else {
        setDeleteError("Unable to delete this run.");
      }
    },
  });

  if (!decodedRunId) {
    return (
      <div className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
        Missing run identifier.{" "}
        <Link to="/runs" className="font-semibold underline">
          Return to run history
        </Link>
        .
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link
          to="/runs"
          className="inline-flex items-center gap-1 text-xs font-semibold text-indigo-700 hover:text-indigo-500"
        >
          &larr; Back to run history
        </Link>

        {detailQuery.isSuccess && (
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to={`/runs?compareWith=${encodeURIComponent(detailQuery.data.run_id)}`}
              className="rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-1.5 text-xs font-semibold text-indigo-800 transition hover:bg-indigo-100"
            >
              Compare with another run
            </Link>

            {confirmingDelete ? (
              <>
                <button
                  type="button"
                  disabled={deleteMutation.isPending}
                  onClick={() => deleteMutation.mutate(detailQuery.data.run_id)}
                  className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-rose-500 disabled:opacity-60"
                >
                  {deleteMutation.isPending ? "Deleting..." : "Confirm delete"}
                </button>
                <button
                  type="button"
                  disabled={deleteMutation.isPending}
                  onClick={() => setConfirmingDelete(false)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                >
                  Cancel
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => {
                  setDeleteError(null);
                  setConfirmingDelete(true);
                }}
                className="rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs font-semibold text-rose-700 transition hover:bg-rose-100"
              >
                Delete run
              </button>
            )}
          </div>
        )}
      </div>

      {deleteError && (
        <div
          role="alert"
          className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-medium text-rose-900"
        >
          {deleteError}
        </div>
      )}

      {detailQuery.isLoading && (
        <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading run {decodedRunId}...
        </div>
      )}

      {detailQuery.isError && (
        <div
          role="alert"
          data-testid="run-detail-error"
          className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-900"
        >
          <p className="font-semibold">Unable to load run {decodedRunId}</p>
          <p className="mt-1 text-xs text-rose-800">
            {detailQuery.error instanceof ApiClientError
              ? detailQuery.error.message
              : "The requested run could not be retrieved."}
          </p>
          <div className="mt-4 flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                void detailQuery.refetch();
              }}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
            >
              Retry
            </button>
            <Link
              to="/runs"
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-100"
            >
              Back to runs
            </Link>
          </div>
        </div>
      )}

      {detailQuery.isSuccess && (
        <>
          <section
            data-testid="run-detail-header"
            className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
          >
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                  detailQuery.data.status === "ok"
                    ? "bg-emerald-100 text-emerald-800"
                    : "bg-amber-100 text-amber-800"
                }`}
              >
                {detailQuery.data.status}
              </span>
              <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-800">
                {detailQuery.data.depth} · {detailQuery.data.rounds_executed}{" "}
                {detailQuery.data.rounds_executed === 1 ? "round" : "rounds"}
              </span>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                tenant: {detailQuery.data.tenant_id ?? "unscoped"}
              </span>
              <span className="font-mono text-xs text-slate-500">
                run: {detailQuery.data.run_id}
              </span>
              {detailQuery.data.trace_id && (
                <span className="font-mono text-xs text-slate-500">
                  trace: {detailQuery.data.trace_id.slice(0, 12)}...
                </span>
              )}
            </div>

            <h1 className="mt-3 text-xl font-semibold text-slate-900">{detailQuery.data.query}</h1>

            <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-600">
              <span>Created: {formatRunTimestamp(detailQuery.data.created_at)}</span>
              <span>Tokens: {detailQuery.data.total_tokens.toLocaleString()}</span>
              <span>Duration: {formatDurationCompact(detailQuery.data.total_duration_ms)}</span>
              <span>Cost: {formatUsd(detailQuery.data.estimated_cost_usd ?? 0)}</span>
              {detailQuery.data.conversation_id && (
                <span className="font-mono">conv: {detailQuery.data.conversation_id}</span>
              )}
            </div>
          </section>

          <ResearchResultsTabs result={detailQuery.data} />
        </>
      )}
    </div>
  );
}
