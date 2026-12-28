import { describe, expect, it } from "vitest";

import type { ResearchResponse } from "../api/client";
import { parseContentDispositionFilename } from "../utils/download";
import {
  CANONICAL_ART50_NOTICE,
  extractEvidenceIdFromHref,
  isSafeExternalUrl,
  linkifyCitationsInMarkdown,
  resolveReportMarkdown,
} from "./citations";

describe("citations helpers", () => {
  it("converts single and grouped inline citations while skipping code spans and fences", () => {
    const input = [
      "Revenue rose 12% [E1] and policies aligned [E2, E3].",
      "Inline code `[E4]` stays untouched.",
      "Already linked [E5](https://example.com) stays untouched.",
      "```ts",
      "const ref = '[E6]';",
      "```",
      "Final note **[E1]**.",
    ].join("\n");

    const output = linkifyCitationsInMarkdown(input);
    expect(output).toContain(
      "Revenue rose 12% [E1](#evidence-E1) and policies aligned [E2](#evidence-E2) [E3](#evidence-E3).",
    );
    expect(output).toContain("Inline code `[E4]` stays untouched.");
    expect(output).toContain("Already linked [E5](https://example.com) stays untouched.");
    expect(output).toContain("const ref = '[E6]';");
    expect(output).toContain("Final note **[E1](#evidence-E1)**.");
  });

  it("extracts valid evidence IDs from internal citation hrefs only", () => {
    expect(extractEvidenceIdFromHref("#evidence-E1")).toBe("E1");
    expect(extractEvidenceIdFromHref("#evidence-E42")).toBe("E42");
    expect(extractEvidenceIdFromHref("#evidence-bad")).toBeNull();
    expect(extractEvidenceIdFromHref("https://example.com")).toBeNull();
    expect(extractEvidenceIdFromHref(undefined)).toBeNull();
  });

  it("validates safe http/https URLs and blocks dangerous schemes", () => {
    expect(isSafeExternalUrl("https://example.com/report?id=1")).toBe(
      "https://example.com/report?id=1",
    );
    expect(isSafeExternalUrl("http://docs.internal/policy")).toBe("http://docs.internal/policy");
    expect(isSafeExternalUrl("javascript:alert(1)")).toBeNull();
    expect(isSafeExternalUrl("data:text/html,<script>alert(1)</script>")).toBeNull();
    expect(isSafeExternalUrl("vbscript:msgbox(1)")).toBeNull();
    expect(isSafeExternalUrl("not-a-url")).toBeNull();
    expect(isSafeExternalUrl(null)).toBeNull();
  });

  it("sanitizes Content-Disposition attachment filenames", () => {
    expect(
      parseContentDispositionFilename(
        'attachment; filename="research-run-abc123.pdf"',
        "fallback.pdf",
      ),
    ).toBe("research-run-abc123.pdf");
    expect(
      parseContentDispositionFilename('attachment; filename="../../etc/passwd"', "fallback.md"),
    ).toBe(".._.._etc_passwd");
    expect(parseContentDispositionFilename(null, "fallback.json")).toBe("fallback.json");
  });

  it("builds fallback Markdown when result.markdown is absent", () => {
    const sample: ResearchResponse = {
      run_id: "run-fallback-1",
      depth: "standard",
      rounds_executed: 1,
      query: "Audit SLA",
      plan: { query: "Audit SLA", tools: ["rag"], sub_queries: {}, reasoning: "RAG" },
      evidence: [
        {
          evidence_id: "E1",
          source_type: "rag",
          title: "SLA Doc",
          content: "90 days retention.",
          origin_id: "rag:sla",
          trust_level: "verified_internal",
        },
      ],
      report: {
        query: "Audit SLA",
        executive_summary: "Retention is 90 days [E1].",
        key_findings: [{ evidence_id: "E1", claim: "Retention is 90 days." }],
        analysis: "Detailed analysis [E1].",
        contradictions: [],
        limitations: ["Offline dataset only."],
        cited_evidence_ids: ["E1"],
        generated_by_ai_notice: CANONICAL_ART50_NOTICE,
      },
      citation_validation: { is_valid: true, issues: [], valid_cited_ids: ["E1"] },
      total_tokens: 100,
      estimated_cost_usd: 0,
      steps_executed: 4,
      tool_calls_executed: 1,
      total_duration_ms: 40,
      errors: [],
      markdown: null,
      audit_trail: [],
    };

    const md = resolveReportMarkdown(sample);
    expect(md).toContain("# Research Report: Audit SLA");
    expect(md).toContain("Retention is 90 days [E1].");
    expect(md).toContain("## Limitations");
    expect(md).toContain(CANONICAL_ART50_NOTICE);
  });
});
