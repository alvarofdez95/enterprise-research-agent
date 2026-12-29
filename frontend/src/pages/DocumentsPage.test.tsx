import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DocumentSummary, GDPRErasureResponse } from "../api/client";
import { AppRoutes } from "../App";
import { AuthProvider } from "../auth/AuthContext";
import * as downloadUtils from "../utils/download";

async function renderAuthenticatedDocumentsPage() {
  const user = userEvent.setup();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider apiBaseUrlOverride="http://test-api.local">
        <MemoryRouter
          initialEntries={["/documents"]}
          future={{ v7_startTransition: true, v7_relativeSplatPath: true }}
        >
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    </QueryClientProvider>,
  );

  const tokenInput = await screen.findByLabelText(/API Key or JWT/i);
  await user.type(tokenInput, "era_docs_ui_key");
  await user.click(screen.getByRole("button", { name: /^Sign in$/i }));
  await screen.findByRole("heading", { name: /Documents & GDPR/i });
  return { user };
}

describe("DocumentsPage drag-and-drop upload, catalog, and GDPR Art. 17 erasure (U6)", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  it("validates dropped files, uploads via drag & drop, polls background job, filters by subject, and deletes docs", async () => {
    let documents: DocumentSummary[] = [
      {
        doc_id: "global-ai-policy",
        title: "EU AI Act Global Policy",
        tenant_id: null,
        data_subject_id: null,
        trust_level: "verified_internal",
        chunk_count: 4,
        source_file: "eu_ai_act.md",
      },
      {
        doc_id: "acme-contract-01",
        title: "ACME Enterprise SLA",
        tenant_id: "acme",
        data_subject_id: "subject-carlos",
        trust_level: "internal_unverified",
        chunk_count: 2,
        source_file: "acme_sla.md",
      },
    ];
    let jobPollCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const urlString = input instanceof Request ? input.url : String(input);
      const method = input instanceof Request ? input.method : (init?.method ?? "GET");
      const url = new URL(urlString);

      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/runs") {
        return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/documents" && method === "GET") {
        const subject = url.searchParams.get("data_subject_id");
        const filtered = subject
          ? documents.filter((d) => d.data_subject_id === subject)
          : documents;
        return new Response(JSON.stringify({ items: filtered, total: filtered.length }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/documents" && method === "POST") {
        return new Response(
          JSON.stringify({
            job_id: "job-maria-42",
            doc_id: "doc-maria-01",
            filename: "maria_dossier.md",
            tenant_id: "acme",
            data_subject_id: "subject-maria-garcia",
            status: "pending",
            chunks_indexed: 0,
          }),
          { status: 202, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname === "/documents/jobs/job-maria-42" && method === "GET") {
        jobPollCount += 1;
        if (jobPollCount === 1) {
          return new Response(
            JSON.stringify({
              job_id: "job-maria-42",
              doc_id: "doc-maria-01",
              filename: "maria_dossier.md",
              tenant_id: "acme",
              data_subject_id: "subject-maria-garcia",
              status: "processing",
              chunks_indexed: 0,
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        if (!documents.some((d) => d.doc_id === "doc-maria-01")) {
          documents = [
            ...documents,
            {
              doc_id: "doc-maria-01",
              title: "Maria Garcia Dossier",
              tenant_id: "acme",
              data_subject_id: "subject-maria-garcia",
              trust_level: "internal_unverified",
              chunk_count: 3,
              source_file: "maria_dossier.md",
            },
          ];
        }
        return new Response(
          JSON.stringify({
            job_id: "job-maria-42",
            doc_id: "doc-maria-01",
            filename: "maria_dossier.md",
            tenant_id: "acme",
            data_subject_id: "subject-maria-garcia",
            status: "completed",
            chunks_indexed: 3,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      if (url.pathname.startsWith("/documents/") && method === "DELETE") {
        const docId = url.pathname.slice("/documents/".length);
        documents = documents.filter((d) => d.doc_id !== docId);
        return new Response(
          JSON.stringify({ deleted: true, doc_id: docId, deleted_chunk_ids: ["c1", "c2"] }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        );
      }
      return new Response(
        JSON.stringify({ error: { code: "not_found", message: "Not found", run_id: "r" } }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      );
    });

    const { user } = await renderAuthenticatedDocumentsPage();

    // Global document is read-only for non-admin; tenant document has Delete.
    expect(await screen.findByTestId("document-row-global-ai-policy")).toHaveTextContent(
      "Read-only",
    );
    expect(screen.getByTestId("document-row-acme-contract-01")).toHaveTextContent("subject-carlos");

    const dropzone = screen.getByTestId("document-dropzone");

    // Dropping an unsupported file type shows client-side validation error.
    const invalidFile = new File(["binary"], "malware.exe", { type: "application/octet-stream" });
    fireEvent.drop(dropzone, { dataTransfer: { files: [invalidFile] } });
    expect(await screen.findByTestId("upload-validation-error")).toHaveTextContent(
      /Unsupported file type/i,
    );

    // Dropping a valid Markdown file + tagging data_subject_id uploads and polls job to completion.
    const validFile = new File(["# Maria\nConfidential note."], "maria_dossier.md", {
      type: "text/markdown",
    });
    fireEvent.drop(dropzone, { dataTransfer: { files: [validFile] } });
    expect(screen.getByTestId("selected-file-name")).toHaveTextContent("maria_dossier.md");

    await user.type(screen.getByLabelText(/Data Subject ID \(GDPR/i), "subject-maria-garcia");
    await user.click(screen.getByRole("button", { name: /Upload & ingest/i }));

    await waitFor(
      () => {
        expect(screen.getByTestId("ingestion-job-job-maria-42")).toHaveAttribute(
          "data-status",
          "completed",
        );
      },
      { timeout: 3000 },
    );
    expect(await screen.findByTestId("document-row-doc-maria-01")).toHaveTextContent(
      "Maria Garcia Dossier",
    );

    // Filter by data_subject_id shows only Maria's document.
    await user.type(screen.getByLabelText(/Filter by data_subject_id/i), "subject-maria-garcia");
    await user.click(screen.getByRole("button", { name: /^Filter$/i }));
    await waitFor(() => {
      expect(screen.queryByTestId("document-row-acme-contract-01")).not.toBeInTheDocument();
    });
    expect(screen.getByTestId("document-row-doc-maria-01")).toBeInTheDocument();

    // Clear filter restores all documents, then two-step delete removes acme-contract-01.
    await user.click(screen.getByRole("button", { name: /^Clear$/i }));
    expect(await screen.findByTestId("document-row-acme-contract-01")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Delete document acme-contract-01/i }));
    await user.click(screen.getByRole("button", { name: /^Confirm$/i }));
    expect(await screen.findByTestId("documents-status-banner")).toHaveTextContent(
      "Deleted document acme-contract-01 (2 chunks removed).",
    );
    await waitFor(() => {
      expect(screen.queryByTestId("document-row-acme-contract-01")).not.toBeInTheDocument();
    });
  });

  it("executes two-step GDPR Art. 17 erasure, displays ErasureRecord, and downloads JSON receipt", async () => {
    const triggerSpy = vi.spyOn(downloadUtils, "triggerBlobDownload").mockImplementation(() => {});

    let documents: DocumentSummary[] = [
      {
        doc_id: "doc-maria-01",
        title: "Maria Garcia Dossier",
        tenant_id: "acme",
        data_subject_id: "subject-maria-garcia",
        trust_level: "internal_unverified",
        chunk_count: 3,
        source_file: "maria_dossier.md",
      },
    ];

    const erasureReceipt: GDPRErasureResponse = {
      data_subject_id: "subject-maria-garcia",
      tenant_id: "acme",
      deleted_chunk_ids: ["doc-maria-01:0", "doc-maria-01:1", "doc-maria-01:2"],
      index_compacted: true,
      verified_absent: true,
      erased_at: "2026-12-29T00:30:00Z",
      deleted_run_ids: ["run-maria-1"],
      runs_verified_absent: true,
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const urlString = input instanceof Request ? input.url : String(input);
      const method = input instanceof Request ? input.method : (init?.method ?? "GET");
      const url = new URL(urlString);

      if (url.pathname === "/health") {
        return new Response(JSON.stringify({ status: "ok", version: "0.1.0" }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/runs") {
        return new Response(JSON.stringify({ items: [], total: 0, limit: 1, offset: 0 }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/documents" && method === "GET") {
        return new Response(JSON.stringify({ items: documents, total: documents.length }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (url.pathname === "/gdpr/erasure" && method === "POST") {
        documents = [];
        return new Response(JSON.stringify(erasureReceipt), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response(
        JSON.stringify({ error: { code: "not_found", message: "Not found", run_id: "r" } }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      );
    });

    const { user } = await renderAuthenticatedDocumentsPage();

    // Clicking "Erase subject" on the document row pre-fills the GDPR subject input.
    const row = await screen.findByTestId("document-row-doc-maria-01");
    expect(row).toHaveTextContent("subject-maria-garcia");
    await user.click(screen.getByRole("button", { name: /^Erase subject$/i }));
    expect(screen.getByLabelText(/^Data Subject ID$/i)).toHaveValue("subject-maria-garcia");

    // Request erasure opens confirmation box; confirm button stays disabled until checked.
    await user.click(screen.getByRole("button", { name: /Request Art. 17 erasure/i }));
    expect(screen.getByTestId("gdpr-confirm-box")).toBeInTheDocument();
    const confirmButton = screen.getByRole("button", { name: /Confirm permanent erasure/i });
    expect(confirmButton).toBeDisabled();

    await user.click(screen.getByRole("checkbox", { name: /I confirm permanent GDPR Art. 17/i }));
    expect(confirmButton).toBeEnabled();
    await user.click(confirmButton);

    // Receipt renders with verification details and document list clears.
    const receiptCard = await screen.findByTestId("gdpr-erasure-receipt");
    expect(receiptCard).toHaveTextContent("Verified absent");
    expect(receiptCard).toHaveTextContent("Index compacted");
    expect(receiptCard).toHaveTextContent("subject-maria-garcia");
    await waitFor(() => {
      expect(screen.queryByTestId("document-row-doc-maria-01")).not.toBeInTheDocument();
    });

    // Downloading the ErasureRecord triggers JSON Blob download (asserting size/type/filename for Node 22 + jsdom compatibility).
    await user.click(screen.getByRole("button", { name: /Download ErasureRecord JSON/i }));
    expect(triggerSpy).toHaveBeenCalledTimes(1);
    const firstCall = triggerSpy.mock.calls[0];
    expect(firstCall).toBeDefined();
    if (firstCall) {
      const [blob, filename] = firstCall;
      expect(filename).toBe("gdpr-erasure-receipt-subject-maria-garcia.json");
      expect(blob.type).toBe("application/json;charset=utf-8");
      expect(blob.size).toBeGreaterThan(80);
    }
  });
});
