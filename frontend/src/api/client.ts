import createClient, { type Middleware } from "openapi-fetch";

import { ApiClientError, parseApiError, type ApiErrorEnvelope } from "./errors";
import type { components, paths } from "./schema";
import { streamResearchRequest, type ResearchStreamEvent } from "./stream";
import { parseContentDispositionFilename } from "../utils/download";

export { ApiClientError, parseApiError };
export type { ApiErrorEnvelope };

export type ExportFormat = "md" | "json" | "pdf";

export interface ExportRunResult {
  blob: Blob;
  filename: string;
  contentType: string;
}

export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadinessResponse = components["schemas"]["ReadinessResponse"];
export type AdminConfigResponse = components["schemas"]["AdminConfigResponse"];
export type GraphStructureResponse = components["schemas"]["GraphStructureResponse"];
export type PaginatedRunsResponse = components["schemas"]["PaginatedRunsResponse"];
export type StoredRunSummary = components["schemas"]["StoredRunSummary"];
export type RunDeleteResponse = components["schemas"]["RunDeleteResponse"];
export type RunAuditResponse = components["schemas"]["RunAuditResponse"];
export type ResearchRequest = components["schemas"]["ResearchRequest"];
export type ResearchResponse = components["schemas"]["ResearchResponse"];
export type ResearchPlan = components["schemas"]["ResearchPlan"];
export type ResearchReport = components["schemas"]["ResearchReport"];
export type ToolName = ResearchPlan["tools"][number];
export type RunDetailResponse = components["schemas"]["RunDetailResponse"];
export type AuditEvent = components["schemas"]["AuditEvent"];
export type Evidence = components["schemas"]["Evidence"];
export type CitationValidationResult = components["schemas"]["CitationValidationResult"];
export type DocumentListResponse = components["schemas"]["DocumentListResponse"];
export type DocumentSummary = components["schemas"]["DocumentSummary"];
export type DocumentDeleteResponse = components["schemas"]["DocumentDeleteResponse"];
export type DocumentIngestionJob = components["schemas"]["DocumentIngestionJob"];
export type GDPRErasureRequest = components["schemas"]["GDPRErasureRequest"];
export type GDPRErasureResponse = components["schemas"]["GDPRErasureResponse"];

export interface UploadDocumentParams {
  file: File;
  dataSubjectId?: string;
  title?: string;
  docId?: string;
  tenantId?: string;
}

export function getApiBaseUrl(override?: string): string {
  const raw = override ?? import.meta.env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000";
  const trimmed = raw.trim();
  return trimmed ? trimmed.replace(/\/+$/, "") : "http://127.0.0.1:8000";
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
    tenantId?: string;
  }) => Promise<PaginatedRunsResponse>;
  getRunDetail: (runId: string) => Promise<RunDetailResponse>;
  deleteRun: (runId: string) => Promise<RunDeleteResponse>;
  exportRun: (runId: string, format: ExportFormat) => Promise<ExportRunResult>;
  listDocuments: (params?: {
    dataSubjectId?: string;
    tenantId?: string;
  }) => Promise<DocumentListResponse>;
  uploadDocument: (params: UploadDocumentParams) => Promise<DocumentIngestionJob>;
  getDocumentJob: (jobId: string) => Promise<DocumentIngestionJob>;
  deleteDocument: (docId: string) => Promise<DocumentDeleteResponse>;
  eraseDataSubject: (request: GDPRErasureRequest) => Promise<GDPRErasureResponse>;
  getAdminConfig: () => Promise<AdminConfigResponse>;
  getMetrics: () => Promise<string>;
  verifyToken: (token: string) => Promise<void>;
  streamResearch: (
    request: ResearchRequest,
    options: {
      signal?: AbortSignal;
      onEvent: (event: ResearchStreamEvent) => void;
    },
  ) => Promise<ResearchResponse>;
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
      const trimmedSearch = params?.search?.trim();
      const trimmedTenant = params?.tenantId?.trim();
      return unwrap(
        raw.GET("/runs", {
          params: {
            query: {
              limit: params?.limit ?? 20,
              offset: params?.offset ?? 0,
              ...(trimmedSearch ? { search: trimmedSearch } : {}),
              ...(trimmedTenant ? { tenant_id: trimmedTenant } : {}),
            },
          },
        }),
        "Unable to fetch research run history.",
      );
    },

    async getRunDetail(runId: string): Promise<RunDetailResponse> {
      return unwrap(
        raw.GET("/runs/{run_id}", {
          params: { path: { run_id: runId } },
        }),
        "Unable to load research run details.",
      );
    },

    async deleteRun(runId: string): Promise<RunDeleteResponse> {
      return unwrap(
        raw.DELETE("/runs/{run_id}", {
          params: { path: { run_id: runId } },
        }),
        "Unable to delete research run.",
      );
    },

    async exportRun(runId: string, format: ExportFormat): Promise<ExportRunResult> {
      const headers: Record<string, string> = {};
      const token = getToken();
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }
      const encodedId = encodeURIComponent(runId);
      const url = `${baseUrl}/runs/${encodedId}/export?format=${encodeURIComponent(format)}`;

      let response: Response;
      try {
        response = await fetch(url, { method: "GET", headers });
      } catch {
        throw new ApiClientError(0, "network_error", "Unable to reach export endpoint.", null);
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
          `Unable to export run as ${format.toUpperCase()}.`,
        );
      }

      const safeFallbackId = runId.replace(/[^A-Za-z0-9._-]/g, "_") || "run";
      const fallbackFilename = `research-run-${safeFallbackId}.${format}`;
      const filename = parseContentDispositionFilename(
        response.headers.get("Content-Disposition"),
        fallbackFilename,
      );
      const contentType = response.headers.get("Content-Type") ?? "application/octet-stream";
      const blob = await response.blob();
      return { blob, filename, contentType };
    },

    async listDocuments(params): Promise<DocumentListResponse> {
      const trimmedSubject = params?.dataSubjectId?.trim();
      const trimmedTenant = params?.tenantId?.trim();
      return unwrap(
        raw.GET("/documents", {
          params: {
            query: {
              ...(trimmedSubject ? { data_subject_id: trimmedSubject } : {}),
              ...(trimmedTenant ? { tenant_id: trimmedTenant } : {}),
            },
          },
        }),
        "Unable to fetch tenant documents.",
      );
    },

    async uploadDocument(params: UploadDocumentParams): Promise<DocumentIngestionJob> {
      const formData = new FormData();
      formData.append("file", params.file, params.file.name);
      if (params.dataSubjectId?.trim()) {
        formData.append("data_subject_id", params.dataSubjectId.trim());
      }
      if (params.title?.trim()) {
        formData.append("title", params.title.trim());
      }
      if (params.docId?.trim()) {
        formData.append("doc_id", params.docId.trim());
      }
      if (params.tenantId?.trim()) {
        formData.append("tenant_id", params.tenantId.trim());
      }

      const headers: Record<string, string> = {};
      const token = getToken();
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }

      let response: Response;
      try {
        response = await fetch(`${baseUrl}/documents`, {
          method: "POST",
          headers,
          body: formData,
        });
      } catch {
        throw new ApiClientError(0, "network_error", "Unable to reach upload endpoint.", null);
      }

      let parsedBody: unknown = null;
      try {
        const rawText = await response.text();
        if (rawText.trim()) {
          parsedBody = JSON.parse(rawText) as unknown;
        }
      } catch {
        parsedBody = null;
      }

      if (!response.ok) {
        throw parseApiError(response.status, parsedBody, "Unable to upload document.");
      }

      return parsedBody as DocumentIngestionJob;
    },

    async getDocumentJob(jobId: string): Promise<DocumentIngestionJob> {
      return unwrap(
        raw.GET("/documents/jobs/{job_id}", {
          params: { path: { job_id: jobId } },
        }),
        "Unable to check document ingestion job status.",
      );
    },

    async deleteDocument(docId: string): Promise<DocumentDeleteResponse> {
      return unwrap(
        raw.DELETE("/documents/{doc_id}", {
          params: { path: { doc_id: docId } },
        }),
        "Unable to delete document.",
      );
    },

    async eraseDataSubject(request: GDPRErasureRequest): Promise<GDPRErasureResponse> {
      return unwrap(
        raw.POST("/gdpr/erasure", {
          body: request,
        }),
        "Unable to execute GDPR Art. 17 erasure.",
      );
    },

    async getAdminConfig(): Promise<AdminConfigResponse> {
      return unwrap(raw.GET("/admin/config"), "Unable to load admin configuration.");
    },

    async getMetrics(): Promise<string> {
      const headers: Record<string, string> = {
        Accept: "text/plain; version=0.0.4, text/plain;q=0.9",
      };
      const token = getToken();
      if (token) {
        headers.Authorization = `Bearer ${token}`;
      }

      let response: Response;
      try {
        response = await fetch(`${baseUrl}/metrics`, { method: "GET", headers });
      } catch {
        throw new ApiClientError(0, "network_error", "Unable to reach /metrics endpoint.", null);
      }

      const rawText = await response.text();
      if (!response.ok) {
        let parsedBody: unknown = null;
        try {
          if (rawText.trim()) {
            parsedBody = JSON.parse(rawText) as unknown;
          }
        } catch {
          parsedBody = null;
        }
        throw parseApiError(response.status, parsedBody, "Unable to load Prometheus metrics.");
      }
      return rawText;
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

    async streamResearch(request, options): Promise<ResearchResponse> {
      return streamResearchRequest({
        baseUrl,
        token: getToken(),
        request,
        signal: options.signal,
        onEvent: options.onEvent,
      });
    },
  };
}
