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

  it("downloads run exports with Bearer auth and parses Content-Disposition filename", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("%PDF-1.4\n%%EOF", {
        status: 200,
        headers: {
          "Content-Type": "application/pdf",
          "Content-Disposition": 'attachment; filename="research-run-run-42.pdf"',
        },
      }),
    );

    const client = createApiClient(() => "era_export_token", "http://127.0.0.1:8000");
    const exported = await client.exportRun("run-42", "pdf");

    expect(exported.filename).toBe("research-run-run-42.pdf");
    expect(exported.contentType).toBe("application/pdf");
    expect(exported.blob.size).toBeGreaterThan(0);
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://127.0.0.1:8000/runs/run-42/export?format=pdf");
    expect((init?.headers as Record<string, string>)?.Authorization).toBe(
      "Bearer era_export_token",
    );
  });

  it("passes pagination, search, and tenant filters to listRuns and calls DELETE /runs/{run_id}", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0, limit: 10, offset: 10 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ deleted: true, run_id: "run-del-7" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );

    const client = createApiClient(() => "era_runs_token", "http://127.0.0.1:8000");
    await client.listRuns({ limit: 10, offset: 10, search: "Q4 revenue", tenantId: "acme" });
    const deleted = await client.deleteRun("run-del-7");

    expect(deleted).toEqual({ deleted: true, run_id: "run-del-7" });
    const listReq = fetchMock.mock.calls[0]?.[0] as Request;
    const listUrl = new URL(listReq.url);
    expect(listUrl.pathname).toBe("/runs");
    expect(listUrl.searchParams.get("limit")).toBe("10");
    expect(listUrl.searchParams.get("offset")).toBe("10");
    expect(listUrl.searchParams.get("search")).toBe("Q4 revenue");
    expect(listUrl.searchParams.get("tenant_id")).toBe("acme");

    const delReq = fetchMock.mock.calls[1]?.[0] as Request;
    expect(delReq.method).toBe("DELETE");
    expect(new URL(delReq.url).pathname).toBe("/runs/run-del-7");
    expect(delReq.headers.get("Authorization")).toBe("Bearer era_runs_token");
  });

  it("supports document upload, job polling, listing, deletion, and GDPR Art. 17 erasure", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            job_id: "job-1",
            doc_id: "doc-maria",
            filename: "maria.md",
            tenant_id: "acme",
            data_subject_id: "subject-maria",
            status: "pending",
            chunks_indexed: 0,
          }),
          { status: 202, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            job_id: "job-1",
            doc_id: "doc-maria",
            filename: "maria.md",
            tenant_id: "acme",
            data_subject_id: "subject-maria",
            status: "completed",
            chunks_indexed: 3,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ items: [], total: 0 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ deleted: true, doc_id: "doc-maria", deleted_chunk_ids: ["c1"] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            data_subject_id: "subject-maria",
            tenant_id: "acme",
            deleted_chunk_ids: ["c1"],
            index_compacted: true,
            verified_absent: true,
            deleted_run_ids: ["run-1"],
            runs_verified_absent: true,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );

    const client = createApiClient(() => "era_docs_token", "http://127.0.0.1:8000");
    const file = new File(["# Maria note"], "maria.md", { type: "text/markdown" });

    const job = await client.uploadDocument({
      file,
      dataSubjectId: "subject-maria",
      title: "Maria Note",
    });
    expect(job.job_id).toBe("job-1");
    expect(fetchMock.mock.calls[0]?.[0]).toBe("http://127.0.0.1:8000/documents");
    const uploadInit = fetchMock.mock.calls[0]?.[1];
    expect((uploadInit?.headers as Record<string, string>)?.Authorization).toBe(
      "Bearer era_docs_token",
    );
    expect(uploadInit?.body).toBeInstanceOf(FormData);

    const completedJob = await client.getDocumentJob("job-1");
    expect(completedJob.status).toBe("completed");
    expect(completedJob.chunks_indexed).toBe(3);

    await client.listDocuments({ dataSubjectId: "subject-maria" });
    const listReq = fetchMock.mock.calls[2]?.[0] as Request;
    expect(new URL(listReq.url).searchParams.get("data_subject_id")).toBe("subject-maria");

    const deleted = await client.deleteDocument("doc-maria");
    expect(deleted.deleted).toBe(true);

    const receipt = await client.eraseDataSubject({ data_subject_id: "subject-maria" });
    expect(receipt.verified_absent).toBe(true);
    expect(receipt.deleted_run_ids).toEqual(["run-1"]);
  });

  it("fetches Prometheus /metrics with Bearer header and surfaces 403 errors", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response('era_research_runs_total{status="ok"} 3\n', {
          status: 200,
          headers: { "Content-Type": "text/plain; version=0.0.4; charset=utf-8" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: { code: "forbidden", message: "Admin role required.", run_id: "req-403" },
          }),
          { status: 403, headers: { "Content-Type": "application/json" } },
        ),
      );

    const client = createApiClient(() => "era_admin_token", "http://127.0.0.1:8000");
    const text = await client.getMetrics();
    expect(text).toContain('era_research_runs_total{status="ok"} 3');
    const [url, init] = fetchMock.mock.calls[0] ?? [];
    expect(url).toBe("http://127.0.0.1:8000/metrics");
    expect((init?.headers as Record<string, string>)?.Authorization).toBe("Bearer era_admin_token");

    await expect(client.getMetrics()).rejects.toMatchObject({
      status: 403,
      code: "forbidden",
      runId: "req-403",
    });
  });
});
