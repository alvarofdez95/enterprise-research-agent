import createClient, { type Middleware } from "openapi-fetch";

import type { components, paths } from "./schema";

export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];
export type AdminConfigResponse = components["schemas"]["AdminConfigResponse"];
export type GraphStructureResponse = components["schemas"]["GraphStructureResponse"];
export type PaginatedRunsResponse = components["schemas"]["PaginatedRunsResponse"];
export type ResearchRequest = components["schemas"]["ResearchRequest"];
export type ResearchResponse = components["schemas"]["ResearchResponse"];
export type RunDetailResponse = components["schemas"]["RunDetailResponse"];
export type AuditEvent = components["schemas"]["AuditEvent"];
export type Evidence = components["schemas"]["Evidence"];
export type CitationValidationResult = components["schemas"]["CitationValidationResult"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentIngestionJob = components["schemas"]["DocumentIngestionJob"];
export type GDPRErasureResponse = components["schemas"]["GDPRErasureResponse"];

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

export function getApiBaseUrl(override?: string): string {
  const raw = override ?? import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";
  const trimmed = raw.trim();
  return trimmed ? trimmed.replace(/\/+$/, "") : "http://127.0.0.1:8000";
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

export interface EnterpriseApiClient {
  readonly baseUrl: string;
  readonly raw: ReturnType<typeof createClient<paths>>;
  getHealth: () => Promise<HealthResponse>;
  getReady: () => Promise<ReadinessResponse>;
  getGraph: () => Promise<GraphStructureResponse>;
  listRuns: (params?: {
    limit?: number;
    offset?: number;
    search?: string;
  }) => Promise<PaginatedRunsResponse>;
  getAdminConfig: () => Promise<AdminConfigResponse>;
  verifyToken: (token: string) => Promise<void>;
}

export function createApiClient(
  getToken: () => string | null,
  baseUrlOverride?: string,
): EnterpriseApiClient {
  const baseUrl = getApiBaseUrl(baseUrlOverride);
  const raw = createClient<paths>({ baseUrl });

  const authMiddleware: Middleware = {
    async onRequest({ request }) {
      const token = getToken();
      if (token && !request.headers.has("Authorization")) {
        request.headers.set("Authorization", `Bearer ${token}`);
      }
      return request;
    },
  };

  raw.use(authMiddleware);

  async function unwrap<T>(
    promise: Promise<{ data?: T; error?: unknown; response: Response }>,
    fallbackMessage: string,
  ): Promise<T> {
    const { data, error, response } = await promise;
    if (error !== undefined || data === undefined) {
      throw parseApiError(response.status, error, fallbackMessage);
    }
    return data;
  }

  return {
    baseUrl,
    raw,

    async getHealth(): Promise<HealthResponse> {
      return unwrap(raw.GET("/health"), "Unable to reach /health endpoint.");
    },

    async getReady(): Promise<ReadinessResponse> {
      const { data, error, response } = await raw.GET("/ready");
      if (data !== undefined) {
        return data;
      }
      // /ready returns 503 with a valid ReadinessResponse JSON body when degraded.
      if (
        response.status === 503 &&
        error &&
        typeof error === "object" &&
        "checks" in error &&
        "status" in error
      ) {
        return error as ReadinessResponse;
      }
      throw parseApiError(response.status, error, "Unable to read /ready status.");
    },

    async getGraph(): Promise<GraphStructureResponse> {
      return unwrap(raw.GET("/graph"), "Unable to load graph topology.");
    },

    async listRuns(params): Promise<PaginatedRunsResponse> {
      return unwrap(
        raw.GET("/runs", {
          params: {
            query: {
              limit: params?.limit ?? 20,
              offset: params?.offset ?? 0,
              search: params?.search,
            },
          },
        }),
        "Unable to fetch research run history.",
      );
    },

    async getAdminConfig(): Promise<AdminConfigResponse> {
      return unwrap(raw.GET("/admin/config"), "Unable to load admin configuration.");
    },

    async verifyToken(token: string): Promise<void> {
      const trimmed = token.trim();
      if (!trimmed) {
        throw new ApiClientError(400, "empty_token", "Please enter an API key or JWT token.");
      }
      const { error, response } = await raw.GET("/runs", {
        params: { query: { limit: 1, offset: 0 } },
        headers: { Authorization: `Bearer ${trimmed}` },
      });
      if (!response.ok) {
        throw parseApiError(
          response.status,
          error,
          response.status === 401
            ? "Invalid or expired Bearer credential."
            : "Failed to verify credential against the API.",
        );
      }
    },
  };
}
