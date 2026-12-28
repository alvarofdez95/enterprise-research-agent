import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";

import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";
import { RunComparisonView } from "../components/RunComparisonView";

export function RunComparePage() {
  const { apiClient } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();

  const runAId = searchParams.get("a")?.trim() ?? "";
  const runBId = searchParams.get("b")?.trim() ?? "";
  const validPair = Boolean(runAId && runBId && runAId !== runBId);

  const leftQuery = useQuery({
    queryKey: ["run", runAId],
    queryFn: () => apiClient.getRunDetail(runAId),
    enabled: validPair,
  });

  const rightQuery = useQuery({
    queryKey: ["run", runBId],
    queryFn: () => apiClient.getRunDetail(runBId),
    enabled: validPair,
  });

  if (!validPair) {
    return (
      <div
        data-testid="compare-invalid-selection"
        className="rounded-2xl border border-amber-200 bg-amber-50 p-6 text-sm text-amber-950"
      >
        <p className="font-semibold">Select two distinct runs to compare</p>
        <p className="mt-1 text-xs text-amber-800">
          Choose two runs from the Run History table to inspect side-by-side metrics, tools,
          evidence overlap, and reports.
        </p>
        <Link
          to="/runs"
          className="mt-4 inline-block rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
        >
          Go to Run History
        </Link>
      </div>
    );
  }

  if (leftQuery.isLoading || rightQuery.isLoading) {
    return (
      <div className="rounded-2xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
        Loading runs {runAId} and {runBId} for comparison...
      </div>
    );
  }

  if (leftQuery.isError || rightQuery.isError || !leftQuery.data || !rightQuery.data) {
    const failedError = leftQuery.error ?? rightQuery.error;
    return (
      <div
        role="alert"
        data-testid="compare-error"
        className="rounded-2xl border border-rose-200 bg-rose-50 p-6 text-sm text-rose-900"
      >
        <p className="font-semibold">Unable to load both runs for comparison</p>
        <p className="mt-1 text-xs text-rose-800">
          {failedError instanceof ApiClientError
            ? failedError.message
            : "One or both requested runs could not be retrieved."}
        </p>
        <div className="mt-4 flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              void leftQuery.refetch();
              void rightQuery.refetch();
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
    );
  }

  return (
    <RunComparisonView
      leftRun={leftQuery.data}
      rightRun={rightQuery.data}
      onSwap={() => {
        setSearchParams({ a: runBId, b: runAId }, { replace: true });
      }}
    />
  );
}
