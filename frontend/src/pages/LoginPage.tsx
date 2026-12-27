import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";

import { ApiClientError } from "../api/client";
import { useAuth } from "../auth/useAuth";

interface LocationState {
  from?: string;
}

export function LoginPage() {
  const { login, apiBaseUrl, apiClient } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const redirectTarget = (location.state as LocationState | null)?.from ?? "/";

  const [credential, setCredential] = useState("");
  const [showCredential, setShowCredential] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [errorRunId, setErrorRunId] = useState<string | null>(null);

  const healthQuery = useQuery({
    queryKey: ["health", apiBaseUrl],
    queryFn: () => apiClient.getHealth(),
    retry: false,
  });

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setErrorMessage(null);
    setErrorRunId(null);

    if (!credential.trim()) {
      setErrorMessage("Enter an API key or signed Bearer JWT to continue.");
      return;
    }

    setSubmitting(true);
    try {
      await login(credential);
      navigate(redirectTarget, { replace: true });
    } catch (err: unknown) {
      if (err instanceof ApiClientError) {
        setErrorMessage(err.message);
        setErrorRunId(err.runId);
      } else {
        setErrorMessage(
          `Cannot connect to API at ${apiBaseUrl}. Verify the backend server and CORS settings.`,
        );
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-slate-950 px-4 py-12 text-slate-100">
      <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900/90 p-8 shadow-2xl">
        <div className="mb-6 flex items-start justify-between gap-3">
          <div>
            <p className="text-xs font-semibold uppercase tracking-widest text-indigo-400">
              Enterprise Research Agent
            </p>
            <h1 className="mt-1 text-2xl font-semibold text-white">Sign in with Bearer token</h1>
          </div>

          <span
            data-testid="api-health-pill"
            className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium ${
              healthQuery.isSuccess
                ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30"
                : healthQuery.isError
                  ? "bg-rose-500/15 text-rose-300 ring-1 ring-rose-500/30"
                  : "bg-slate-800 text-slate-300"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                healthQuery.isSuccess
                  ? "bg-emerald-400"
                  : healthQuery.isError
                    ? "bg-rose-400"
                    : "bg-slate-400"
              }`}
            />
            {healthQuery.isSuccess
              ? `API v${healthQuery.data.version}`
              : healthQuery.isError
                ? "API unreachable"
                : "Checking API"}
          </span>
        </div>

        <p className="mb-6 text-sm text-slate-300">
          Authenticate with a tenant API key or HS256 JWT. Your tenant scope and role are derived
          strictly by the backend at{" "}
          <code className="rounded bg-slate-800 px-1.5 py-0.5 text-xs text-indigo-300">
            {apiBaseUrl}
          </code>
          .
        </p>

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div>
            <label htmlFor="bearer-token" className="block text-sm font-medium text-slate-200">
              API Key or JWT
            </label>
            <div className="mt-1.5 flex rounded-lg border border-slate-700 bg-slate-950 focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-500/30">
              <input
                id="bearer-token"
                name="bearer-token"
                type={showCredential ? "text" : "password"}
                value={credential}
                onChange={(e) => setCredential(e.target.value)}
                autoComplete="off"
                spellCheck={false}
                placeholder="Paste your Bearer API key or JWT"
                className="w-full rounded-l-lg bg-transparent px-3.5 py-2.5 text-sm text-white placeholder-slate-500 focus:outline-none"
                disabled={submitting}
              />
              <button
                type="button"
                onClick={() => setShowCredential((prev) => !prev)}
                aria-label={showCredential ? "Hide credential" : "Show credential"}
                className="px-3 text-xs font-medium text-slate-400 hover:text-slate-200 focus:outline-none"
              >
                {showCredential ? "Hide" : "Show"}
              </button>
            </div>
          </div>

          {errorMessage && (
            <div
              role="alert"
              className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3.5 py-2.5 text-sm text-rose-200"
            >
              <p>{errorMessage}</p>
              {errorRunId && (
                <p className="mt-1 font-mono text-xs text-rose-300/80">Request ID: {errorRunId}</p>
              )}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-400 focus:ring-offset-2 focus:ring-offset-slate-900 disabled:cursor-not-allowed disabled:opacity-60"
          >
            {submitting ? "Verifying credential..." : "Sign in"}
          </button>
        </form>

        <div className="mt-6 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs text-slate-400">
          <p className="font-medium text-slate-300">In-memory session security</p>
          <p className="mt-1">
            Credentials remain strictly in browser memory and are never saved to{" "}
            <code className="text-slate-300">localStorage</code> or{" "}
            <code className="text-slate-300">sessionStorage</code>. Refreshing the tab clears your
            session automatically.
          </p>
        </div>
      </div>
    </div>
  );
}
