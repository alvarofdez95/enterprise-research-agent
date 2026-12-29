import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import { PreferencesProvider } from "./PreferencesContext";

function collectSourceFiles(dir: string): string[] {
  const results: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      results.push(...collectSourceFiles(full));
    } else if (
      /\.(ts|tsx)$/.test(entry) &&
      !entry.endsWith(".test.ts") &&
      !entry.endsWith(".test.tsx")
    ) {
      results.push(full);
    }
  }
  return results;
}

describe("Cross-cutting quality: theme, i18n ES/EN, responsive nav, WCAG AA, and XSS hygiene (U8)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.documentElement.classList.remove("dark");
    document.documentElement.lang = "en";
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("toggles dark mode, ES/EN translations, skip-to-main link, and mobile navigation without writing storage", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.endsWith("/ready")) {
        return new Response(
          JSON.stringify({
            status: "ready",
            version: "0.1.0",
            checks: { llm: { status: "ok", detail: "configured" } },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 5, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    const user = userEvent.setup();
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <PreferencesProvider>
        <QueryClientProvider client={queryClient}>
          <AuthProvider apiBaseUrlOverride="http://test-api.local">
            <MemoryRouter
              initialEntries={["/"]}
              future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
            >
              <AppRoutes />
            </MemoryRouter>
          </AuthProvider>
        </QueryClientProvider>
      </PreferencesProvider>,
    );

    await user.type(await screen.findByLabelText(/API Key or JWT/i), "era_u8_test_key");
    await user.click(screen.getByRole("button", { name: /^Sign in$/i }));
    expect(await screen.findByRole("heading", { name: /Research Console/i })).toBeInTheDocument();

    // Skip-to-main accessibility link points to #main-content.
    const skipLink = screen.getByRole("link", { name: /Skip to main content/i });
    expect(skipLink).toHaveAttribute("href", "#main-content");

    // Light/dark theme toggle updates html.dark and aria-pressed.
    const themeToggle = screen.getByTestId("theme-toggle");
    expect(themeToggle).toHaveAttribute("aria-pressed", "false");
    await user.click(themeToggle);
    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(themeToggle).toHaveAttribute("aria-pressed", "true");

    // ES/EN locale toggle updates document lang and UI strings.
    await user.click(screen.getByTestId("locale-toggle"));
    expect(document.documentElement.lang).toBe("es");
    expect(screen.getByRole("heading", { name: /Consola de Investigación/i })).toBeInTheDocument();

    // Responsive mobile menu opens and closes cleanly.
    const menuButton = screen.getByTestId("mobile-nav-toggle");
    expect(menuButton).toHaveAttribute("aria-expanded", "false");
    await user.click(menuButton);
    expect(menuButton).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByTestId("mobile-navigation")).toBeInTheDocument();

    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("enforces zero dangerouslySetInnerHTML usage across frontend source files", () => {
    const srcRoot = resolve(process.cwd(), "src");
    const files = collectSourceFiles(srcRoot);
    expect(files.length).toBeGreaterThan(10);

    const offenders: string[] = [];
    for (const file of files) {
      const content = readFileSync(file, "utf-8");
      if (/dangerouslySetInnerHTML\s*[=:]/.test(content)) {
        offenders.push(file);
      }
    }
    expect(offenders).toEqual([]);
  });
});
