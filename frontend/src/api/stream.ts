import { ApiClientError, parseApiError } from "./errors";
import type { components } from "./schema";

type CitationValidationResult = components["schemas"]["CitationValidationResult"];
type Evidence = components["schemas"]["Evidence"];
type ResearchPlan = components["schemas"]["ResearchPlan"];
type ResearchReport = components["schemas"]["ResearchReport"];
type ResearchRequest = components["schemas"]["ResearchRequest"];
type ResearchResponse = components["schemas"]["ResearchResponse"];
type ToolName = ResearchPlan["tools"][number];

export type StreamEventType =
  | "run_started"
  | "router_planned"
  | "deep_round_planned"
  | "deep_research_stopped"
  | "tool_executed"
  | "tool_failed"
  | "tool_fallback_triggered"
  | "evidence_fused"
  | "report_token"
  | "report_ready"
  | "report_repaired"
  | "citations_validated"
  | "run_completed"
  | "error";

export type StreamEventStatus = "ok" | "warning" | "error";

export interface StreamErrorPayload {
  code: string;
  message: string;
  run_id: string;
}

export interface ResearchStreamEventData {
  plan?: ResearchPlan;
  merged_plan?: ResearchPlan;
  round?: number;
  reason?: string;
  tool?: ToolName;
  evidence_count?: number;
  error?: string | StreamErrorPayload;
  timed_out?: boolean;
  evidence?: Evidence[];
  report?: ResearchReport;
  attempt?: number;
  citation_validation?: CitationValidationResult;
  result?: ResearchResponse;
  token?: string;
  [key: string]: unknown;
}

export interface ResearchStreamEvent {
  event_id: string;
  run_id: string;
  timestamp: string;
  event_type: StreamEventType;
  node: string;
  tenant_id?: string | null;
  duration_ms: number;
  status: StreamEventStatus;
  details: Record<string, string | number | boolean | null>;
  data?: ResearchStreamEventData | null;
}

export interface SseFrame {
  id?: string;
  event?: string;
  data: string;
}

export class StreamAbortedError extends Error {
  constructor(message = "Research stream cancelled by user.") {
    super(message);
    this.name = "StreamAbortedError";
  }
}

export interface SseParser {
  feed: (chunk: string) => void;
  finish: () => void;
}

/**
 * Incremental Server-Sent Events parser following the WHATWG EventSource framing spec.
 * Handles arbitrary chunk splits, CRLF/LF/CR endings, comments, and multi-line data fields.
 */
export function createSseParser(onFrame: (frame: SseFrame) => void): SseParser {
  let buffer = "";
  let pendingCarriageReturn = false;
  let currentId: string | undefined;
  let currentEvent: string | undefined;
  let dataLines: string[] = [];

  function dispatchIfReady() {
    if (dataLines.length === 0) {
      currentId = undefined;
      currentEvent = undefined;
      return;
    }
    const frame: SseFrame = {
      data: dataLines.join("\n"),
    };
    if (currentId !== undefined) {
      frame.id = currentId;
    }
    if (currentEvent !== undefined) {
      frame.event = currentEvent;
    }
    currentId = undefined;
    currentEvent = undefined;
    dataLines = [];
    onFrame(frame);
  }

  function processLine(line: string) {
    if (line === "") {
      dispatchIfReady();
      return;
    }
    if (line.startsWith(":")) {
      return;
    }
    const colonIdx = line.indexOf(":");
    let field: string;
    let value: string;
    if (colonIdx === -1) {
      field = line;
      value = "";
    } else {
      field = line.slice(0, colonIdx);
      value = line.slice(colonIdx + 1);
      if (value.startsWith(" ")) {
        value = value.slice(1);
      }
    }

    if (field === "data") {
      dataLines.push(value);
    } else if (field === "event") {
      currentEvent = value;
    } else if (field === "id") {
      currentId = value;
    }
  }

  function drainLines(text: string) {
    buffer += text;
    let lineStart = 0;
    for (let i = 0; i < buffer.length; i += 1) {
      const ch = buffer[i];
      if (ch === "\n") {
        processLine(buffer.slice(lineStart, i));
        lineStart = i + 1;
      } else if (ch === "\r") {
        processLine(buffer.slice(lineStart, i));
        if (i + 1 < buffer.length && buffer[i + 1] === "\n") {
          i += 1;
        }
        lineStart = i + 1;
      }
    }
    buffer = buffer.slice(lineStart);
  }

  return {
    feed(chunk: string) {
      if (!chunk) {
        return;
      }
      let normalized = chunk;
      if (pendingCarriageReturn) {
        pendingCarriageReturn = false;
        if (normalized.startsWith("\n")) {
          normalized = normalized.slice(1);
        }
      }
      if (normalized.endsWith("\r")) {
        pendingCarriageReturn = true;
        normalized = normalized.slice(0, -1) + "\n";
      }
      drainLines(normalized);
    },

    finish() {
      pendingCarriageReturn = false;
      if (buffer.length > 0) {
        processLine(buffer);
        buffer = "";
      }
      dispatchIfReady();
    },
  };
}

function isAbortLike(err: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) {
    return true;
  }
  if (err instanceof StreamAbortedError) {
    return true;
  }
  if (err instanceof Error && err.name === "AbortError") {
    return true;
  }
  return false;
}

function extractStreamError(event: ResearchStreamEvent): ApiClientError {
  const errObj = event.data?.error;
  if (errObj && typeof errObj === "object") {
    const code = typeof errObj.code === "string" && errObj.code ? errObj.code : "stream_error";
    const message =
      typeof errObj.message === "string" && errObj.message
        ? errObj.message
        : "Research execution failed.";
    const runId = typeof errObj.run_id === "string" && errObj.run_id ? errObj.run_id : event.run_id;
    return new ApiClientError(500, code, message, runId);
  }
  const detailCode =
    typeof event.details.code === "string" && event.details.code
      ? event.details.code
      : "stream_error";
  const detailMsg =
    typeof event.details.message === "string" && event.details.message
      ? event.details.message
      : "Research execution failed.";
  return new ApiClientError(500, detailCode, detailMsg, event.run_id || null);
}

export interface StreamResearchParams {
  baseUrl: string;
  token: string | null;
  request: ResearchRequest;
  signal?: AbortSignal;
  onEvent: (event: ResearchStreamEvent) => void;
}

/**
 * Streams live Server-Sent Events from POST /research/stream using fetch + ReadableStream.
 * Resolves with the final ResearchResponse from run_completed, throws StreamAbortedError
 * when cancelled via AbortSignal, or throws ApiClientError on HTTP/mid-stream errors.
 */
export async function streamResearchRequest({
  baseUrl,
  token,
  request,
  signal,
  onEvent,
}: StreamResearchParams): Promise<ResearchResponse> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let response: Response;
  try {
    response = await fetch(`${baseUrl}/research/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify(request),
      signal,
    });
  } catch (err: unknown) {
    if (isAbortLike(err, signal)) {
      throw new StreamAbortedError();
    }
    throw new ApiClientError(
      0,
      "network_error",
      "Unable to connect to the research stream endpoint.",
      null,
    );
  }

  if (!response.ok) {
    let parsedBody: unknown = null;
    try {
      const rawText = await response.text();
      if (rawText.trim()) {
        parsedBody = JSON.parse(rawText) as unknown;
      }
    } catch {
      parsedBody = null;
    }
    throw parseApiError(
      response.status,
      parsedBody,
      response.status === 401
        ? "Session expired or Bearer token rejected."
        : "Research request failed.",
    );
  }

  if (!response.body) {
    throw new ApiClientError(
      502,
      "empty_stream",
      "Server returned an empty response body for the research stream.",
      null,
    );
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let finalResult: ResearchResponse | null = null;
  let streamError: ApiClientError | null = null;
  let lastRunId: string | null = null;

  const parser = createSseParser((frame) => {
    let parsed: ResearchStreamEvent;
    try {
      parsed = JSON.parse(frame.data) as ResearchStreamEvent;
    } catch {
      throw new ApiClientError(
        502,
        "invalid_stream_payload",
        "Received malformed JSON event from research stream.",
        lastRunId,
      );
    }

    if (typeof parsed.run_id === "string" && parsed.run_id) {
      lastRunId = parsed.run_id;
    }

    onEvent(parsed);

    if (parsed.event_type === "run_completed" && parsed.data?.result) {
      finalResult = parsed.data.result;
    } else if (parsed.event_type === "error") {
      streamError = extractStreamError(parsed);
    }
  });

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) {
        break;
      }
      if (value) {
        parser.feed(decoder.decode(value, { stream: true }));
      }
      if (streamError !== null) {
        throw streamError;
      }
    }
    const trailing = decoder.decode();
    if (trailing) {
      parser.feed(trailing);
    }
    parser.finish();
  } catch (err: unknown) {
    if (isAbortLike(err, signal)) {
      throw new StreamAbortedError();
    }
    if (err instanceof ApiClientError) {
      throw err;
    }
    throw new ApiClientError(
      502,
      "stream_read_error",
      "Connection interrupted while reading research stream.",
      lastRunId,
    );
  } finally {
    try {
      await reader.cancel();
    } catch {
      // Stream may already be closed or locked by cancellation; ignore cleanup noise.
    }
    reader.releaseLock();
  }

  if (streamError !== null) {
    throw streamError;
  }
  if (finalResult === null) {
    throw new ApiClientError(
      502,
      "stream_truncated",
      "Research stream closed before emitting a final result.",
      lastRunId,
    );
  }
  return finalResult;
}
