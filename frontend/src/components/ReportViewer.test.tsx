import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ResearchResponse } from "../api/client";
import { createApiClient } from "../api/client";
import { AuthContext, type AuthContextValue } from "../auth/useAuth";
import { CANONICAL_ART50_NOTICE } from "../research/citations";
import * as downloadUtils from "../utils/download";
import { ReportViewer } from "./ReportViewer";

function makeResearchResult(overrides: Partial<ResearchResponse> = {}): ResearchResponse {
  const base: ResearchResponse = {
    run_id: "run-viewer-1",
    depth: "standard",
    rounds_executed: 1,
    query: "Compare Q4 revenue, draft policy, and external market update",
    plan: {
      query: "Compare Q4 revenue, draft policy, and external market update",
      tools: ["sql_query", "rag", "web_search"],
      sub_queries: {},
      reasoning: "Multi-source comparison.",
    },
    evidence: [
      {
        evidence_id: "E1",
        source_type: "sql_query",
        title: "Q4 Revenue Table",
        content: "Q4 Enterprise Cloud revenue reached 4.2M EUR.",
        origin_id: "sql:revenue_q4",
        trust_level: "verified_internal",
        tenant_id: "acme",
      },
      {
        evidence_id: "E2",
        source_type: "rag",
        title: "Draft Retention Memo",
        content: "Draft note proposing 120-day retention for analytics.",
        origin_id: "rag:memo_draft_2026",
        trust_level: "internal_unverified",
        tenant_id: "acme",
      },
      {
        evidence_id: "E3",
        source_type: "web_search",
        title: "External Analyst Blog",
        content:
          "Untrusted note with raw HTML <script>window.__xss=true</script><img src=x onerror=alert(1)> payload.",
        origin_id: "web:analyst_post",
        url: "https://market.example.org/q4-report",
        trust_level: "external_untrusted",
      },
    ],
    report: {
      query: "Compare Q4 revenue, draft policy, and external market update",
      executive_summary: "Revenue hit 4.2M EUR [E1] while external notes [E2, E3] differ.",
      key_findings: [
        { evidence_id: "E1", claim: "Revenue hit 4.2M EUR." },
        { evidence_id: "E3", claim: "External source reports mixed guidance." },
      ],
      analysis: "Cross-referencing [E1], [E2], and [E3].",
      contradictions: [],
      limitations: [],
      cited_evidence_ids: ["E1", "E2", "E3"],
      generated_by_ai_notice: CANONICAL_ART50_NOTICE,
    },
    citation_validation: {
      is_valid: true,
      issues: [],
      valid_cited_ids: ["E1", "E2", "E3"],
    },
    total_tokens: 840,
    estimated_cost_usd: 0,
    steps_executed: 4,
    tool_calls_executed: 3,
    total_duration_ms: 190,
    errors: [],
    markdown: [
      "# Research Report: Q4 Comparison",
      "",
      "## Executive Summary",
      "Revenue hit 4.2M EUR [E1] while additional sources [E2, E3] provide context.",
      "",
      "## Untrusted Markdown Injection Check",
      '<script>window.__mdXss = true;</script><img src="x" onerror="alert(1)" />',
      "[Malicious link](javascript:alert(1)) and [Safe link](https://docs.example.com/guide).",
      "",
      `*${CANONICAL_ART50_NOTICE}*`,
    ].join("\n"),
    audit_trail: [],
  };
  return Object.assign(base, overrides);
}

function renderReportViewer(result: ResearchResponse) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const apiClient = createApiClient(() => "era_viewer_token", "http://test-api.local");
  const authValue: AuthContextValue = {
    token: "era_viewer_token",
    session: {
      authMethod: "api_key",
      subject: null,
      tenantId: "acme",
      role: "user",
      tokenPreview: "era_...oken",
    },
    isAuthenticated: true,
    apiBaseUrl: "http://test-api.local",
    apiClient,
    login: vi.fn(),
    logout: vi.fn(),
  };

  return render(
    <QueryClientProvider client={queryClient}>
      <AuthContext.Provider value={authValue}>
        <ReportViewer result={result} />
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

describe("ReportViewer and EvidenceDrawer", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders sanitized Markdown, neutralizes XSS, and opens evidence panel on hover and click", async () => {
    const user = userEvent.setup();
    const { container } = renderReportViewer(makeResearchResult());

    // Always-visible EU AI Act Art. 50 disclosure and valid citations badge.
    expect(screen.getByTestId("art50-notice")).toHaveTextContent("EU AI Act Art. 50 notice");
    expect(screen.getByTestId("citation-validation-badge")).toHaveTextContent(
      "Citations verified (3)",
    );

    // XSS payloads in Markdown must never produce executable script tags, onerror attributes, or javascript: links.
    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("img[onerror]")).toBeNull();
    const allLinks = Array.from(container.querySelectorAll("a"));
    expect(allLinks.some((a) => a.getAttribute("href")?.startsWith("javascript:"))).toBe(false);
    expect(allLinks.some((a) => a.getAttribute("href") === "https://docs.example.com/guide")).toBe(
      true,
    );

    // Hovering [E1] opens the side panel with verified_internal evidence.
    const e1Link = screen.getByTestId("citation-link-E1");
    await user.hover(e1Link);
    const drawer = await screen.findByTestId("evidence-drawer");
    expect(drawer).toHaveTextContent("Q4 Revenue Table");
    expect(drawer).toHaveTextContent("verified_internal");
    expect(drawer).toHaveTextContent("sql:revenue_q4");

    // Hovering [E2] while unpinned updates the panel to internal_unverified evidence.
    await user.hover(screen.getByTestId("citation-link-E2"));
    expect(drawer).toHaveTextContent("Draft Retention Memo");
    expect(drawer).toHaveTextContent("internal_unverified");

    // Clicking [E3] pins external_untrusted evidence and renders HTML content strictly as plain text.
    await user.click(screen.getByTestId("citation-link-E3"));
    expect(drawer).toHaveTextContent("External Analyst Blog");
    expect(drawer).toHaveTextContent("external_untrusted");
    expect(drawer).toHaveTextContent("External untrusted source");
    expect(screen.getByTestId("evidence-content")).toHaveTextContent(
      "<script>window.__xss=true</script>",
    );
    expect(container.querySelector("script")).toBeNull();

    const externalLink = screen.getByRole("link", {
      name: "https://market.example.org/q4-report",
    });
    expect(externalLink).toHaveAttribute("rel", "noopener noreferrer");

    // Hovering [E1] while [E3] is pinned keeps [E3] open.
    await user.hover(e1Link);
    expect(drawer).toHaveTextContent("External Analyst Blog");

    // Pressing Escape closes the drawer.
    await user.keyboard("{Escape}");
    expect(screen.queryByTestId("evidence-drawer")).not.toBeInTheDocument();
  });

  it("shows citation validation issues and handles unresolved citation clicks gracefully", async () => {
    const user = userEvent.setup();
    const invalidResult = makeResearchResult({
      markdown: "## Summary\nClaim referencing missing source [E99].",
      citation_validation: {
        is_valid: false,
        issues: [
          {
            code: "unknown_evidence_id",
            evidence_id: "E99",
            message: "Evidence ID E99 does not exist in fused evidence.",
          },
          {
            code: "missing_url",
            evidence_id: "E3",
            message: "External web evidence E3 is missing a source URL.",
          },
        ],
        valid_cited_ids: [],
      },
    });

    renderReportViewer(invalidResult);

    expect(screen.getByTestId("citation-validation-badge")).toHaveTextContent(
      "Citation issues (2)",
    );
    const issuesPanel = screen.getByTestId("citation-issues-panel");
    expect(issuesPanel).toHaveTextContent("unknown_evidence_id");
    expect(issuesPanel).toHaveTextContent("Evidence ID E99 does not exist in fused evidence.");
    expect(issuesPanel).toHaveTextContent("missing_url");

    await user.click(screen.getByTestId("citation-link-E99"));
    const drawer = await screen.findByTestId("evidence-drawer");
    expect(drawer).toHaveTextContent("Unresolved citation [E99]");
  });

  it("copies Markdown to clipboard and downloads MD, JSON, and PDF via /runs/{run_id}/export", async () => {
    const user = userEvent.setup();
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText: writeTextMock },
      configurable: true,
    });

    const triggerSpy = vi
      .spyOn(downloadUtils, "triggerBlobDownload")
      .mockImplementation(() => undefined);

    const fetchMock = vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url =
        typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.includes("format=md")) {
        return new Response("# Markdown Export", {
          status: 200,
          headers: {
            "Content-Type": "text/markdown; charset=utf-8",
            "Content-Disposition": 'attachment; filename="research-run-run-viewer-1.md"',
          },
        });
      }
      if (url.includes("format=json")) {
        return new Response('{"run_id":"run-viewer-1"}', {
          status: 200,
          headers: {
            "Content-Type": "application/json",
            "Content-Disposition": 'attachment; filename="research-run-run-viewer-1.json"',
          },
        });
      }
      return new Response("%PDF-1.4\n%%EOF", {
        status: 200,
        headers: {
          "Content-Type": "application/pdf",
          "Content-Disposition": 'attachment; filename="research-run-run-viewer-1.pdf"',
        },
      });
    });

    const result = makeResearchResult();
    renderReportViewer(result);

    // Copy Markdown
    await user.click(screen.getByRole("button", { name: /Copy Markdown/i }));
    expect(writeTextMock).toHaveBeenCalledWith(result.markdown);
    expect(await screen.findByRole("button", { name: /Copied!/i })).toBeInTheDocument();

    // Download MD, JSON, PDF (assert size/type/filename instead of cross-realm instanceof Blob).
    await user.click(screen.getByRole("button", { name: /Download MD/i }));
    await waitFor(() => {
      expect(triggerSpy).toHaveBeenCalledTimes(1);
    });
    const [mdBlob, mdFilename] = triggerSpy.mock.calls[0] ?? [];
    expect(mdFilename).toBe("research-run-run-viewer-1.md");
    expect(mdBlob?.size).toBe("# Markdown Export".length);
    expect(mdBlob?.type).toContain("text/markdown");

    await user.click(screen.getByRole("button", { name: /Download JSON/i }));
    await waitFor(() => {
      expect(triggerSpy).toHaveBeenCalledTimes(2);
    });
    const [jsonBlob, jsonFilename] = triggerSpy.mock.calls[1] ?? [];
    expect(jsonFilename).toBe("research-run-run-viewer-1.json");
    expect(jsonBlob?.size).toBe('{"run_id":"run-viewer-1"}'.length);
    expect(jsonBlob?.type).toContain("application/json");

    await user.click(screen.getByRole("button", { name: /Download PDF/i }));
    await waitFor(() => {
      expect(triggerSpy).toHaveBeenCalledTimes(3);
    });
    const [pdfBlob, pdfFilename] = triggerSpy.mock.calls[2] ?? [];
    expect(pdfFilename).toBe("research-run-run-viewer-1.pdf");
    expect(pdfBlob?.size).toBe("%PDF-1.4\n%%EOF".length);
    expect(pdfBlob?.type).toContain("application/pdf");

    // Verify Bearer header was passed on export requests.
    const [, firstInit] = fetchMock.mock.calls[0] ?? [];
    expect((firstInit?.headers as Record<string, string>)?.Authorization).toBe(
      "Bearer era_viewer_token",
    );
  });

  it("shows accessible error banner if export endpoint fails", async () => {
    const user = userEvent.setup();
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          error: {
            code: "not_found",
            message: "Run 'run-viewer-1' not found.",
            run_id: "req-exp-404",
          },
        }),
        { status: 404, headers: { "Content-Type": "application/json" } },
      ),
    );

    renderReportViewer(makeResearchResult());
    await user.click(screen.getByRole("button", { name: /Download PDF/i }));

    const alert = await screen.findByTestId("report-action-error");
    expect(alert).toHaveTextContent("Run 'run-viewer-1' not found.");
    expect(alert).toHaveTextContent("req-exp-404");
  });
});
