import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AppRoutes } from "../App";
import { AuthProvider } from "./AuthContext";

function renderApp(initialEntries: string[] = ["/"]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider apiBaseUrlOverride="http://test-api.local">
        <MemoryRouter
          initialEntries={initialEntries}
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        >
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );
}

function makeUnsignedDisplayJwt(payload: Record<string, unknown>): string {
  const encode = (obj: Record<string, unknown>) =>
    btoa(JSON.stringify(obj)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.signature_stub`;
}

describe("In-memory auth and login flow", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("redirects unauthenticated users to /login and shows API health badge", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    renderApp(["/"]);

    expect(await screen.findByText(/Sign in with Bearer token/i)).toBeInTheDocument();
    expect(await screen.findByTestId("api-health-pill")).toHaveTextContent("API v0.1.0");
  });

  it("shows backend error and run_id on invalid API key without touching web storage", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = input instanceof Request ? input.url : String(input);
      if (url.endsWith("/health")) {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({
          error: {
            code: "authentication_failed",
            message: "Invalid or unrecognized authentication token.",
            run_id: "req-auth-fail-1",
          },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      );
    });

    renderApp(["/login"]);

    const input = await screen.findByLabelText(/API Key or JWT/i);
    await user.type(input, "era_invalid_key_123");
    await user.click(screen.getByRole("button", { name: /^Sign in$/i }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Invalid or unrecognized authentication token.");
    expect(alert).toHaveTextContent("req-auth-fail-1");
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("stores valid JWT strictly in memory, navigates to workspace, and clears on sign out", async () => {
    const user = userEvent.setup();
    const jwt = makeUnsignedDisplayJwt({
      sub: "analyst@acme.example",
      tenant_id: "acme",
      role: "user",
    });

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
            checks: {
              llm: { status: "ok", detail: "configured" },
              database: { status: "ok", detail: "reachable" },
              mcp: { status: "ok", detail: "reachable" },
            },
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ items: [], total: 0, limit: 5, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    });

    renderApp(["/login"]);

    const input = await screen.findByLabelText(/API Key or JWT/i);
    expect(input).toHaveAttribute("type", "password");
    await user.click(screen.getByRole("button", { name: /Show credential/i }));
    expect(input).toHaveAttribute("type", "text");

    await user.type(input, jwt);
    await user.click(screen.getByRole("button", { name: /^Sign in$/i }));

    expect(await screen.findByText(/Research Console/i)).toBeInTheDocument();
    expect(screen.getByText(/analyst@acme.example/i)).toBeInTheDocument();
    expect(screen.getByText("acme")).toBeInTheDocument();

    // Security invariant: token is NEVER written to localStorage or sessionStorage.
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);

    await user.click(screen.getByRole("button", { name: /Sign out/i }));
    await waitFor(() => {
      expect(screen.getByText(/Sign in with Bearer token/i)).toBeInTheDocument();
    });
  });
});
