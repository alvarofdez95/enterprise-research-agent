export interface ApiErrorEnvelope {
  error?: {
    code?: string;
    message?: string;
    run_id?: string;
  };
  detail?: string;
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly runId: string | null;

  constructor(status: number, code: string, message: string, runId: string | null = null) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.runId = runId;
  }
}

export function parseApiError(
  status: number,
  body: unknown,
  fallbackMessage = "Request failed.",
): ApiClientError {
  if (body && typeof body === "object") {
    const envelope = body as ApiErrorEnvelope;
    if (envelope.error && typeof envelope.error === "object") {
      const code =
        typeof envelope.error.code === "string" && envelope.error.code
          ? envelope.error.code
          : `http_${status}`;
      const message =
        typeof envelope.error.message === "string" && envelope.error.message
          ? envelope.error.message
          : fallbackMessage;
      const runId =
        typeof envelope.error.run_id === "string" && envelope.error.run_id
          ? envelope.error.run_id
          : null;
      return new ApiClientError(status, code, message, runId);
    }
    if (typeof envelope.detail === "string" && envelope.detail) {
      return new ApiClientError(status, `http_${status}`, envelope.detail, null);
    }
  }
  return new ApiClientError(status, `http_${status}`, fallbackMessage, null);
}
