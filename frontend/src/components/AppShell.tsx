import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";

import { useAuth } from "../auth/useAuth";
import { usePreferences } from "../preferences/usePreferences";

export function AppShell() {
  const { session, apiBaseUrl, logout } = useAuth();
  const { theme, toggleTheme, locale, toggleLocale, t } = usePreferences();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const navItems: ReadonlyArray<{ to: string; label: string; end?: boolean }> = [
    { to: "/", label: t.navWorkspace, end: true },
    { to: "/research", label: t.navResearch },
    { to: "/runs", label: t.navRuns },
    { to: "/documents", label: t.navDocuments },
    ...(session?.role !== "user" ? [{ to: "/admin", label: t.navAdmin }] : []),
  ];

  const navLinkClass = ({ isActive }: { isActive: boolean }) =>
    `rounded-md px-3 py-1.5 text-sm font-medium transition ${
      isActive
        ? "bg-indigo-50 text-indigo-700"
        : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
    }`;

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:rounded-lg focus:bg-indigo-600 focus:px-4 focus:py-2 focus:text-sm focus:font-semibold focus:text-white focus:shadow-lg"
      >
        {t.skipToMain}
      </a>

      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex min-w-0 items-center gap-4 lg:gap-6">
            <div className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-xs font-bold text-white"
              >
                ER
              </span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold leading-tight text-slate-900">
                  {t.brandTitle}
                </p>
                <p className="truncate text-xs text-slate-500">{apiBaseUrl}</p>
              </div>
            </div>

            <nav aria-label="Main navigation" className="hidden items-center gap-1 md:flex">
              {navItems.map((item) => (
                <NavLink key={item.to} to={item.to} end={item.end} className={navLinkClass}>
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              data-testid="locale-toggle"
              onClick={toggleLocale}
              aria-label={t.languageLabel}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 font-mono text-xs font-semibold uppercase text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {locale.toUpperCase()}
            </button>

            <button
              type="button"
              data-testid="theme-toggle"
              onClick={toggleTheme}
              aria-pressed={theme === "dark"}
              aria-label={theme === "dark" ? t.switchToLight : t.switchToDark}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-indigo-500"
            >
              {theme === "dark" ? t.themeLight : t.themeDark}
            </button>

            {session && (
              <div className="hidden items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs text-slate-700 lg:flex">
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
              {t.signOut}
            </button>

            <button
              type="button"
              data-testid="mobile-nav-toggle"
              aria-expanded={mobileMenuOpen}
              aria-controls="mobile-navigation"
              aria-label={mobileMenuOpen ? t.closeMenu : t.openMenu}
              onClick={() => setMobileMenuOpen((prev) => !prev)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 md:hidden"
            >
              {mobileMenuOpen ? "Close" : "Menu"}
            </button>
          </div>
        </div>

        {mobileMenuOpen && (
          <nav
            id="mobile-navigation"
            data-testid="mobile-navigation"
            aria-label="Mobile navigation"
            className="border-t border-slate-200 bg-white px-4 py-3 md:hidden"
          >
            <div className="flex flex-col gap-1">
              {navItems.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  end={item.end}
                  onClick={() => setMobileMenuOpen(false)}
                  className={navLinkClass}
                >
                  {item.label}
                </NavLink>
              ))}
            </div>
          </nav>
        )}
      </header>

      <main id="main-content" tabIndex={-1} className="mx-auto max-w-6xl px-4 py-8 sm:px-6">
        <Outlet />
      </main>
    </div>
  );
}
