import { afterEach, describe, expect, it, vi } from "vitest";

import type { ResearchResponse } from "./client";
import { ApiClientError } from "./errors";
import {
  createSseParser,
  StreamAbortedError,
  streamResearchRequest,
  type ResearchStreamEvent,
  type SseFrame,
} from "./stream";

function encodeSse(event: ResearchStreamEvent): string {
  return `id: ${event.event_id}\nevent: ${event.event_type}\ndata: ${JSON.stringify(event)}\n\n`;
}

function makeSampleResponse(runId = "run-stream-1"): ResearchResponse {
  return {
    run_id: runId,
    depth: "standard",
    rounds_executed: 1,
    query: "Compare Q4 revenue and SLA policy",
    plan: {
      query: "Compare Q4 revenue and SLA policy",
      tools: ["sql_query", "rag"],
      sub_queries: {
        sql_query: "Q4 revenue",
        rag: "SLA policy",
      },
      reasoning: "Requires structured SQL revenue metrics and internal RAG policy docs.",
    },
    evidence: [
      {
        evidence_id: "E1",
        source_type: "sql_query",
        title: "Q4 Revenue",
        content: "Q4 revenue reached 4.2M EUR.",
        origin_id: "sql:q4_rev",
        trust_level: "verified_internal",
      },
    ],
    report: {
      query: "Compare Q4 revenue and SLA policy",
      executive_summary: "Q4 revenue was 4.2M EUR [E1].",
      key_findings: [{ evidence_id: "E1", claim: "Q4 revenue was 4.2M EUR." }],
      analysis: "Detailed analysis citing [E1].",
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1"],
      generated_by_ai_notice:
        "AI-assisted research output (EU AI Act Art. 50 notice). Verify cited sources before high-impact decisions.",
    },
    citation_validation: {
      is_valid: true,
      issues: [],
      valid_cited_ids: ["E1"],
    },
    total_tokens: 420,
    estimated_cost_usd: 0,
    steps_executed: 4,
    tool_calls_executed: 2,
    total_duration_ms: 145.5,
    errors: [],
    markdown: "# Report",
    audit_trail: [],
  };
}

function makeChunkedStream(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
}

describe("createSseParser", () => {
  it("reassembles frames split across chunks, CRLF boundaries, comments, and multi-line data", () => {
    const frames: SseFrame[] = [];
    const parser = createSseParser((frame) => frames.push(frame));

    parser.feed(": keep-alive comment\r");
    parser.feed('\nid: evt-1\r\nevent: run_started\r\ndata: {"a":');
    parser.feed("1}\r\n\r\n");
    parser.feed("id: evt-2\nevent: custom\ndata: line1\ndata: line2\n\n");
    parser.feed("event: trailing\ndata: final-no-newline");
    parser.finish();

    expect(frames).toEqual([
      { id: "evt-1", event: "run_started", data: '{"a":1}' },
      { id: "evt-2", event: "custom", data: "line1\nline2" },
      { event: "trailing", data: "final-no-newline" },
    ]);
  });
});

describe("streamResearchRequest", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("streams ordered SSE events with Bearer header and resolves final ResearchResponse", async () => {
    const sampleResponse = makeSampleResponse("run-ok-1");
    const eventsToSend: ResearchStreamEvent[] = [
      {
        event_id: "e1",
        run_id: "run-ok-1",
        timestamp: "2026-12-28T00:00:00Z",
        event_type: "run_started",
        node: "orchestrator",
        duration_ms: 0,
        status: "ok",
        details: {},
        data: null,
      },
      {
        event_id: "e2",
        run_id: "run-ok-1",
        timestamp: "2026-12-28T00:00:01Z",
        event_type: "run_completed",
        node: "orchestrator",
        duration_ms: 145.5,
        status: "ok",
        details: { total_tokens: 420 },
        data: { result: sampleResponse },
      },
    ];

    const payload = eventsToSend.map(encodeSse).join("");
    // Split mid-frame intentionally to exercise streaming reassembly.
    const midpoint = Math.floor(payload.length / 2);
    const body = makeChunkedStream([payload.slice(0, midpoint), payload.slice(midpoint)]);

    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(body, {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const received: ResearchStreamEvent[] = [];
    const result = await streamResearchRequest({
      baseUrl: "http://127.0.0.1:8000",
      token: "era_test_token",
      request: {
        query: "Compare Q4 revenue and SLA policy",
        depth: "standard",
        include_markdown: true,
        include_audit_trail: true,
      },
      onEvent: (evt) => received.push(evt),
    });

    expect(result.run_id).toBe("run-ok-1");
    expect(received.map((e) => e.event_type)).toEqual(["run_started", "run_completed"]);

    const [, init] = fetchMock.mock.calls[0] ?? [];
    expect((init?.headers as Record<string, string>)?.Authorization).toBe("Bearer era_test_token");
    expect((init?.headers as Record<string, string>)?.Accept).toBe("text/event-stream");
  });

  it("throws ApiClientError on pre-stream HTTP errors with run_id", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "rate_limit_exceeded",
            message: "Rate limit exceeded (10 requests per window).",
            run_id: "req-rl-429",
          },
        }),
        { status: 429, headers: { "Content-Type": "application/json" } },
      ),
    );

    await expect(
      streamResearchRequest({
        baseUrl: "http://127.0.0.1:8000",
        token: "era_test_token",
        request: {
          query: "test",
          depth: "standard",
          include_markdown: true,
          include_audit_trail: true,
        },
        onEvent: vi.fn(),
      }),
    ).rejects.toMatchObject({
      status: 429,
      code: "rate_limit_exceeded",
      runId: "req-rl-429",
    });
  });

  it("emits and throws ApiClientError on mid-stream error SSE frame", async () => {
    const errorEvent: ResearchStreamEvent = {
      event_id: "err-1",
      run_id: "run-budget-1",
      timestamp: "2026-12-28T00:00:02Z",
      event_type: "error",
      node: "orchestrator",
      duration_ms: 25,
      status: "error",
      details: { code: "budget_exceeded", message: "Token budget exceeded." },
      data: {
        error: {
          code: "budget_exceeded",
          message: "Token budget exceeded.",
          run_id: "run-budget-1",
        },
      },
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(makeChunkedStream([encodeSse(errorEvent)]), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    const onEvent = vi.fn();
    await expect(
      streamResearchRequest({
        baseUrl: "http://127.0.0.1:8000",
        token: "era_test_token",
        request: {
          query: "test",
          depth: "standard",
          include_markdown: true,
          include_audit_trail: true,
        },
        onEvent,
      }),
    ).rejects.toSatisfy(
      (err: unknown) =>
        err instanceof ApiClientError &&
        err.code === "budget_exceeded" &&
        err.runId === "run-budget-1",
    );
    expect(onEvent).toHaveBeenCalledWith(errorEvent);
  });

  it("throws StreamAbortedError when AbortController aborts the stream", async () => {
    const controller = new AbortController();

    vi.spyOn(globalThis, "fetch").mockImplementation((_url, init) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => {
          reject(new DOMException("Aborted", "AbortError"));
        });
      });
    });

    const promise = streamResearchRequest({
      baseUrl: "http://127.0.0.1:8000",
      token: "era_test_token",
      request: {
        query: "test",
        depth: "standard",
        include_markdown: true,
        include_audit_trail: true,
      },
      signal: controller.signal,
      onEvent: vi.fn(),
    });

    controller.abort();
    await expect(promise).rejects.toBeInstanceOf(StreamAbortedError);
  });

  it("throws stream_truncated when server closes stream before run_completed", async () => {
    const startEvent: ResearchStreamEvent = {
      event_id: "e1",
      run_id: "run-trunc-1",
      timestamp: "2026-12-28T00:00:00Z",
      event_type: "run_started",
      node: "orchestrator",
      duration_ms: 0,
      status: "ok",
      details: {},
      data: null,
    };

    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(makeChunkedStream([encodeSse(startEvent)]), {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );

    await expect(
      streamResearchRequest({
        baseUrl: "http://127.0.0.1:8000",
        token: "era_test_token",
        request: {
          query: "test",
          depth: "standard",
          include_markdown: true,
          include_audit_trail: true,
        },
        onEvent: vi.fn(),
      }),
    ).rejects.toMatchObject({
      code: "stream_truncated",
      runId: "run-trunc-1",
    });
  });
});
