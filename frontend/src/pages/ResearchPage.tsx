import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useRef, useState } from "react";

import { ApiClientError, type ToolName } from "../api/client";
import { StreamAbortedError } from "../api/stream";
import { useAuth } from "../auth/useAuth";
import { ResearchQueryForm } from "../components/ResearchQueryForm";
import { ResearchStepper } from "../components/ResearchStepper";
import {
  ALL_RESEARCH_SOURCES,
  createInitialResearchStreamState,
  MAX_QUERY_LENGTH,
  RESEARCH_PHASES,
  researchStreamReducer,
  SAMPLE_RESEARCH_QUERIES,
  type ResearchDepth,
} from "../research/researchStreamState";

export function ResearchPage() {
  const { apiClient } = useAuth();
  const queryClient = useQueryClient();

  const [query, setQuery] = useState("");
  const [depth, setDepth] = useState<ResearchDepth>("standard");
  const [enabledSources, setEnabledSources] = useState<ToolName[]>([...ALL_RESEARCH_SOURCES]);
  const [validationError, setValidationError] = useState<string | null>(null);

  const [streamState, dispatch] = useReducer(
    researchStreamReducer,
    undefined,
    createInitialResearchStreamState,
  );

  const abortControllerRef = useRef<AbortController | null>(null);
  const requestSeqRef = useRef(0);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  function handleQueryChange(nextValue: string) {
    setQuery(nextValue);
    if (validationError) {
      setValidationError(null);
    }
  }

  function handleToggleSource(source: ToolName) {
    setValidationError(null);
    setEnabledSources((prev) =>
      prev.includes(source) ? prev.filter((item) => item !== source) : [...prev, source],
    );
  }

  function handleCancel() {
    abortControllerRef.current?.abort();
  }

  function handleReset() {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setValidationError(null);
    dispatch({ type: "RESET" });
  }

  async function handleSubmit() {
    const trimmed = query.trim();
    if (!trimmed) {
      setValidationError("Enter a research question before running.");
      return;
    }
    if (trimmed.length > MAX_QUERY_LENGTH) {
      setValidationError(`Question cannot exceed ${MAX_QUERY_LENGTH} characters.`);
      return;
    }
    if (enabledSources.length === 0) {
      setValidationError("Select at least one research source.");
      return;
    }

    setValidationError(null);
    abortControllerRef.current?.abort();

    const controller = new AbortController();
    abortControllerRef.current = controller;
    const seq = requestSeqRef.current + 1;
    requestSeqRef.current = seq;

    dispatch({
      type: "START_STREAM",
      query: trimmed,
      depth,
      enabledSources,
    });

    try {
      await apiClient.streamResearch(
        {
          query: trimmed,
          include_markdown: true,
          include_audit_trail: true,
        },
        {
          signal: controller.signal,
          onEvent: (event) => {
            if (requestSeqRef.current !== seq) {
              return;
            }
            dispatch({ type: "STREAM_EVENT", event });
          },
        },
      );

      if (requestSeqRef.current === seq) {
        void queryClient.invalidateQueries({ queryKey: ["runs"] });
      }
    } catch (err: unknown) {
      if (requestSeqRef.current !== seq) {
        return;
      }
      if (err instanceof StreamAbortedError) {
        dispatch({ type: "STREAM_CANCELLED" });
        return;
      }
      if (err instanceof ApiClientError) {
        dispatch({
          type: "STREAM_ERROR",
          error: {
            code: err.code,
            message: err.message,
            runId: err.runId,
          },
        });
        return;
      }
      dispatch({
        type: "STREAM_ERROR",
        error: {
          code: "unexpected_error",
          message: "An unexpected error occurred while streaming research progress.",
          runId: null,
        },
      });
    } finally {
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
      }
    }
  }

  const isStreaming = streamState.status === "streaming";
  const hasRunOutput = streamState.status !== "idle";

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Live Research</h1>
          <p className="mt-1 text-sm text-slate-600">
            Query enterprise SQL, tenant RAG documents, web context, and MCP tools with real-time
            progress and verifiable citations.
          </p>
        </div>
      </div>

      <ResearchQueryForm
        query={query}
        onQueryChange={handleQueryChange}
        depth={depth}
        onDepthChange={setDepth}
        enabledSources={enabledSources}
        onToggleSource={handleToggleSource}
        isStreaming={isStreaming}
        hasRunOutput={hasRunOutput}
        validationError={validationError}
        onSubmit={() => {
          void handleSubmit();
        }}
        onCancel={handleCancel}
        onReset={handleReset}
      />

      {streamState.status === "idle" && (
        <section
          data-testid="research-empty-state"
          className="rounded-2xl border border-dashed border-slate-300 bg-white/80 p-6"
        >
          <h2 className="text-sm font-semibold text-slate-900">
            Ready to run multi-source research
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            Every run executes a 5-stage auditable graph (
            {RESEARCH_PHASES.map((p) => p.label).join(" -> ")}) and enforces citation verification
            plus the EU AI Act Art. 50 disclosure.
          </p>
          <div className="mt-4">
            <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Try an example query
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              {SAMPLE_RESEARCH_QUERIES.map((sample) => (
                <button
                  key={sample}
                  type="button"
                  onClick={() => handleQueryChange(sample)}
                  className="rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-left text-xs text-slate-700 transition hover:border-indigo-300 hover:bg-indigo-50 hover:text-indigo-900 focus:outline-none focus:ring-2 focus:ring-indigo-500"
                >
                  {sample}
                </button>
              ))}
            </div>
          </div>
        </section>
      )}

      {hasRunOutput && <ResearchStepper state={streamState} />}

      {streamState.status === "cancelled" && (
        <div
          role="status"
          data-testid="research-cancelled-banner"
          className="rounded-2xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900"
        >
          <p className="font-semibold">Research stream cancelled</p>
          <p className="mt-1 text-xs text-amber-800">
            The active SSE connection was aborted via AbortController. You can adjust your question
            and run again at any time.
          </p>
        </div>
      )}

      {streamState.status === "error" && streamState.error && (
        <div
          role="alert"
          data-testid="research-error-banner"
          className="rounded-2xl border border-rose-300 bg-rose-50 p-4 text-sm text-rose-900"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="font-semibold">Research execution failed</p>
            <span className="rounded-full bg-rose-100 px-2.5 py-0.5 font-mono text-xs text-rose-800">
              {streamState.error.code}
            </span>
          </div>
          <p className="mt-1 text-sm text-rose-800">{streamState.error.message}</p>
          {streamState.error.runId && (
            <p className="mt-1.5 font-mono text-xs text-rose-700">
              Run ID: {streamState.error.runId}
            </p>
          )}
        </div>
      )}

      {streamState.status === "completed" && streamState.result && (
        <section
          data-testid="research-result-summary"
          className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">Report ready</h2>
              <p className="mt-0.5 text-xs text-slate-500">
                {streamState.result.evidence.length} evidence items ·{" "}
                {streamState.result.total_tokens} tokens · {streamState.result.steps_executed} steps
                · {streamState.result.tool_calls_executed} tool calls ·{" "}
                {Math.round(streamState.result.total_duration_ms)} ms
              </p>
            </div>
            <span
              className={`rounded-full px-3 py-1 text-xs font-semibold ${
                streamState.result.citation_validation.is_valid
                  ? "bg-emerald-100 text-emerald-800"
                  : "bg-amber-100 text-amber-800"
              }`}
            >
              {streamState.result.citation_validation.is_valid
                ? "Citations verified"
                : `${streamState.result.citation_validation.issues?.length ?? 0} citation issues`}
            </span>
          </div>

          <div className="mt-4 rounded-xl border border-indigo-100 bg-indigo-50/50 px-4 py-3 text-xs text-indigo-950">
            {streamState.result.report.generated_by_ai_notice}
          </div>

          <div className="mt-4 space-y-3">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Executive summary
              </h3>
              <p className="mt-1 text-sm leading-relaxed text-slate-800">
                {streamState.result.report.executive_summary}
              </p>
            </div>

            {streamState.result.report.key_findings &&
              streamState.result.report.key_findings.length > 0 && (
                <div>
                  <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Key findings
                  </h3>
                  <ul className="mt-1.5 space-y-1.5 text-sm text-slate-800">
                    {streamState.result.report.key_findings.map((finding, idx) => (
                      <li key={`${finding.evidence_id}-${idx}`} className="flex items-start gap-2">
                        <span className="mt-0.5 shrink-0 rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-indigo-800">
                          [{finding.evidence_id}]
                        </span>
                        <span>{finding.claim}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
          </div>
        </section>
      )}
    </div>
  );
}
