import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiClientError, createApiClient, getApiBaseUrl, parseApiError } from "./client";

describe("API client", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("normalizes trailing slashes on base URL", () => {
    expect(getApiBaseUrl("https://api.example.com///")).toBe("https://api.example.com");
    expect(getApiBaseUrl("  http://localhost:8000/  ")).toBe("http://localhost:8000");
  });

  it("parses uniform backend error envelopes with run_id", () => {
    const err = parseApiError(401, {
      error: {
        code: "authentication_failed",
        message: "Invalid or unrecognized authentication token.",
        run_id: "req-401-xyz",
      },
    });
    expect(err).toBeInstanceOf(ApiClientError);
    expect(err.status).toBe(401);
    expect(err.code).toBe("authentication_failed");
    expect(err.message).toBe("Invalid or unrecognized authentication token.");
    expect(err.runId).toBe("req-401-xyz");
  });

  it("injects Bearer Authorization header from in-memory getter and parses /runs", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ items: [], total: 0, limit: 20, offset: 0 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );

    const client = createApiClient(() => "era_in_memory_token", "http://127.0.0.1:8000");
    const page = await client.listRuns();

    expect(page.total).toBe(0);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const firstArg = fetchMock.mock.calls[0]?.[0];
    expect(firstArg).toBeInstanceOf(Request);
    const sentRequest = firstArg as Request;
    expect(sentRequest.headers.get("Authorization")).toBe("Bearer era_in_memory_token");
  });

  it("throws ApiClientError when verifyToken receives 401", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "authentication_failed",
            message: "Invalid token",
            run_id: "req-bad-key",
          },
        }),
        { status: 401, headers: { "Content-Type": "application/json" } },
      ),
    );

    const client = createApiClient(() => null, "http://127.0.0.1:8000");
    await expect(client.verifyToken("wrong-key")).rejects.toMatchObject({
      status: 401,
      code: "authentication_failed",
      runId: "req-bad-key",
    });
  });
});
