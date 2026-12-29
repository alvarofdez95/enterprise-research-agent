import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth/useAuth";

export function AppShell() {
  const { session, apiBaseUrl, logout } = useAuth();

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3 sm:px-6">
          <div className="flex items-center gap-6">
            <div className="flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600 text-xs font-bold text-white">
                ER
              </span>
              <div>
                <p className="text-sm font-semibold leading-tight text-slate-900">
                  Enterprise Research Agent
                </p>
                <p className="text-xs text-slate-500">{apiBaseUrl}</p>
              </div>
            </div>

            <nav aria-label="Main navigation" className="flex items-center gap-1">
              <NavLink
                to="/"
                end
                className={({ isActive }) =>
                  `rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`
                }
              >
                Workspace
              </NavLink>
              <NavLink
                to="/research"
                className={({ isActive }) =>
                  `rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`
                }
              >
                Research
              </NavLink>
              <NavLink
                to="/runs"
                className={({ isActive }) =>
                  `rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`
                }
              >
                Runs
              </NavLink>
              <NavLink
                to="/documents"
                className={({ isActive }) =>
                  `rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    isActive
                      ? "bg-indigo-50 text-indigo-700"
                      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                  }`
                }
              >
                Documents
              </NavLink>
              {session?.role !== "user" && (
                <NavLink
                  to="/admin"
                  className={({ isActive }) =>
                    `rounded-md px-3 py-1.5 text-sm font-medium transition ${
                      isActive
                        ? "bg-indigo-50 text-indigo-700"
                        : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                    }`
                  }
                >
                  Admin
                </NavLink>
              )}
            </nav>
          </div>

          <div className="flex items-center gap-3">
            {session && (
              <div className="hidden items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs text-slate-700 sm:flex">
                <span className="font-semibold uppercase text-indigo-700">
                  {session.authMethod === "jwt" ? "JWT" : "API Key"}
                </span>
                {session.tenantId && (
                  <span className="rounded bg-indigo-100 px-1.5 py-0.5 font-mono text-indigo-800">
                    {session.tenantId}
                  </span>
                )}
                {session.role && (
                  <span className="rounded bg-slate-200 px-1.5 py-0.5 font-medium text-slate-700">
                    {session.role}
                  </span>
                )}
                <span className="font-mono text-slate-500">{session.tokenPreview}</span>
              </div>
            )}

            <button
              type="button"
              onClick={logout}
              className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
