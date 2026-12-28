import type { FormEvent, KeyboardEvent } from "react";

import type { ToolName } from "../api/client";
import {
  ALL_RESEARCH_SOURCES,
  MAX_QUERY_LENGTH,
  RESEARCH_SOURCE_OPTIONS,
  type ResearchDepth,
} from "../research/researchStreamState";

interface ResearchQueryFormProps {
  query: string;
  onQueryChange: (value: string) => void;
  depth: ResearchDepth;
  onDepthChange: (depth: ResearchDepth) => void;
  enabledSources: ToolName[];
  onToggleSource: (source: ToolName) => void;
  isStreaming: boolean;
  hasRunOutput: boolean;
  validationError: string | null;
  onSubmit: () => void;
  onCancel: () => void;
  onReset: () => void;
}

export function ResearchQueryForm({
  query,
  onQueryChange,
  depth,
  onDepthChange,
  enabledSources,
  onToggleSource,
  isStreaming,
  hasRunOutput,
  validationError,
  onSubmit,
  onCancel,
  onReset,
}: ResearchQueryFormProps) {
  const charCount = query.length;
  const isAtLimit = charCount >= MAX_QUERY_LENGTH;
  const isNearLimit = charCount >= Math.floor(MAX_QUERY_LENGTH * 0.9);
  const hasCustomSourceSubset =
    enabledSources.length > 0 && enabledSources.length < ALL_RESEARCH_SOURCES.length;

  function handleFormSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isStreaming) {
      onSubmit();
    }
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !isStreaming) {
      event.preventDefault();
      onSubmit();
    }
  }

  return (
    <form
      onSubmit={handleFormSubmit}
      className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"
      noValidate
    >
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <label htmlFor="research-query" className="text-sm font-semibold text-slate-900">
          Research question
        </label>
        <span
          id="query-char-counter"
          data-testid="query-char-counter"
          className={`font-mono text-xs ${
            isAtLimit
              ? "font-semibold text-rose-600"
              : isNearLimit
                ? "font-medium text-amber-600"
                : "text-slate-500"
          }`}
        >
          {charCount} / {MAX_QUERY_LENGTH}
        </span>
      </div>

      <textarea
        id="research-query"
        name="research-query"
        rows={4}
        maxLength={MAX_QUERY_LENGTH}
        value={query}
        onChange={(e) => onQueryChange(e.target.value)}
        onKeyDown={handleKeyDown}
        disabled={isStreaming}
        aria-invalid={validationError !== null}
        aria-describedby={
          validationError ? "query-char-counter query-validation-error" : "query-char-counter"
        }
        placeholder="Ask a multi-source enterprise question (e.g. combine SQL revenue metrics with internal policies and web context)..."
        className="mt-2 w-full resize-y rounded-xl border border-slate-300 bg-slate-50/50 px-3.5 py-2.5 text-sm text-slate-900 placeholder-slate-400 transition focus:border-indigo-500 focus:bg-white focus:outline-none focus:ring-2 focus:ring-indigo-500/20 disabled:cursor-not-allowed disabled:opacity-60"
      />

      {validationError && (
        <p
          id="query-validation-error"
          role="alert"
          className="mt-2 text-xs font-medium text-rose-600"
        >
          {validationError}
        </p>
      )}

      <div className="mt-5 grid gap-5 lg:grid-cols-12">
        <div className="lg:col-span-5">
          <p
            id="depth-label"
            className="text-xs font-semibold uppercase tracking-wide text-slate-500"
          >
            Research depth
          </p>
          <div
            role="radiogroup"
            aria-labelledby="depth-label"
            className="mt-2 grid grid-cols-2 gap-2"
          >
            {(
              [
                {
                  id: "standard",
                  label: "Standard",
                  hint: "Single-pass synthesis",
                },
                {
                  id: "deep",
                  label: "Deep",
                  hint: "Multi-round analysis",
                },
              ] as const
            ).map((option) => {
              const selected = depth === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  disabled={isStreaming}
                  onClick={() => onDepthChange(option.id)}
                  className={`rounded-xl border px-3 py-2 text-left transition focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-60 ${
                    selected
                      ? "border-indigo-600 bg-indigo-50/80 text-indigo-950"
                      : "border-slate-200 bg-white text-slate-700 hover:border-slate-300 hover:bg-slate-50"
                  }`}
                >
                  <span className="block text-sm font-semibold">{option.label}</span>
                  <span className="block text-xs text-slate-500">{option.hint}</span>
                </button>
              );
            })}
          </div>
          {depth === "deep" && (
            <p className="mt-2 text-xs text-indigo-700">
              Deep mode decomposes the question into sub-questions and runs a bounded follow-up
              round when report limitations are detected (governed by BudgetGuard).
            </p>
          )}
        </div>

        <fieldset className="lg:col-span-7" disabled={isStreaming}>
          <legend className="text-xs font-semibold uppercase tracking-wide text-slate-500">
            Enabled sources ({enabledSources.length} / {ALL_RESEARCH_SOURCES.length})
          </legend>
          <div className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-5">
            {RESEARCH_SOURCE_OPTIONS.map((source) => {
              const active = enabledSources.includes(source.id);
              return (
                <button
                  key={source.id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => onToggleSource(source.id)}
                  title={source.description}
                  className={`flex flex-col rounded-xl border px-3 py-2 text-left transition focus:outline-none focus:ring-2 focus:ring-indigo-500 disabled:cursor-not-allowed disabled:opacity-60 ${
                    active
                      ? "border-indigo-600 bg-indigo-50/80 text-indigo-950"
                      : "border-slate-200 bg-white text-slate-500 hover:border-slate-300 hover:text-slate-700"
                  }`}
                >
                  <span className="flex items-center justify-between gap-1 text-xs font-semibold">
                    <span>{source.shortLabel}</span>
                    <span
                      className={`h-2 w-2 rounded-full ${
                        active ? "bg-indigo-600" : "bg-slate-300"
                      }`}
                    />
                  </span>
                  <span className="mt-0.5 truncate text-[11px] text-slate-500">{source.label}</span>
                </button>
              );
            })}
          </div>
          {hasCustomSourceSubset && (
            <p className="mt-2 text-xs text-slate-500">
              Source preferences highlighted in the live stepper; the backend router remains
              governed by server-side ToolPolicy.
            </p>
          )}
        </fieldset>
      </div>

      <div className="mt-6 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-4">
        <p className="text-xs text-slate-500">
          Streams live LangGraph events over{" "}
          <code className="font-mono">POST /research/stream</code>. Press{" "}
          <kbd className="rounded border border-slate-300 bg-slate-100 px-1 py-0.5 font-mono text-[10px]">
            Ctrl
          </kbd>
          +
          <kbd className="rounded border border-slate-300 bg-slate-100 px-1 py-0.5 font-mono text-[10px]">
            Enter
          </kbd>{" "}
          to run.
        </p>

        <div className="flex items-center gap-2">
          {!isStreaming && hasRunOutput && (
            <button
              type="button"
              onClick={onReset}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              Reset
            </button>
          )}

          {isStreaming ? (
            <>
              <button
                type="button"
                onClick={onCancel}
                className="rounded-lg border border-rose-300 bg-rose-50 px-4 py-2 text-sm font-semibold text-rose-700 transition hover:bg-rose-100 focus:outline-none focus:ring-2 focus:ring-rose-500"
              >
                Cancel stream
              </button>
              <button
                type="submit"
                disabled
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white opacity-75"
              >
                <span
                  aria-hidden="true"
                  className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-white/40 border-t-white"
                />
                Running...
              </button>
            </>
          ) : (
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2"
            >
              Run research
            </button>
          )}
        </div>
      </div>
    </form>
  );
}
