import type { Evidence, ResearchResponse } from "../api/client";

export type TrustLevel = Evidence["trust_level"];

export const CANONICAL_ART50_NOTICE =
  "AI-assisted research output (EU AI Act Art. 50 notice). Verify cited sources before high-impact decisions.";

export interface TrustLevelMeta {
  id: TrustLevel;
  label: string;
  shortLabel: string;
  description: string;
  badgeClass: string;
  dotClass: string;
}

export const TRUST_LEVEL_META: Record<TrustLevel, TrustLevelMeta> = {
  verified_internal: {
    id: "verified_internal",
    label: "Verified Internal",
    shortLabel: "verified_internal",
    description: "Curated internal policy, database, or signed enterprise source.",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-800",
    dotClass: "bg-emerald-500",
  },
  internal_unverified: {
    id: "internal_unverified",
    label: "Internal Unverified",
    shortLabel: "internal_unverified",
    description: "Internal content uploaded or retrieved without formal verification.",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-800",
    dotClass: "bg-amber-500",
  },
  external_untrusted: {
    id: "external_untrusted",
    label: "External Untrusted",
    shortLabel: "external_untrusted",
    description: "External web or third-party data. Treat as untrusted and verify independently.",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-800",
    dotClass: "bg-rose-500",
  },
};

export function getTrustLevelMeta(level: TrustLevel): TrustLevelMeta {
  return TRUST_LEVEL_META[level];
}

/**
 * Validates that a URL uses an explicit http:// or https:// protocol.
 * Blocks javascript:, data:, vbscript:, and malformed URLs.
 */
export function isSafeExternalUrl(url: string | null | undefined): string | null {
  if (!url) {
    return null;
  }
  const trimmed = url.trim();
  if (!trimmed) {
    return null;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "http:" || parsed.protocol === "https:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

export const EVIDENCE_HREF_PREFIX = "#evidence-";
const SINGLE_CITATION_ID_RE = /^E\d+$/;
const CITATION_BRACKET_RE = /\[(E\d+(?:\s*,\s*E\d+)*)\](?!\()/g;

/**
 * Extracts an evidence ID (e.g. "E1") from an internal citation anchor href ("#evidence-E1").
 */
export function extractEvidenceIdFromHref(href: string | undefined): string | null {
  if (!href || !href.startsWith(EVIDENCE_HREF_PREFIX)) {
    return null;
  }
  const id = href.slice(EVIDENCE_HREF_PREFIX.length);
  return SINGLE_CITATION_ID_RE.test(id) ? id : null;
}

function replaceCitationsInPlainSegment(segment: string): string {
  return segment.replace(CITATION_BRACKET_RE, (_full, group: string) => {
    const ids = group
      .split(",")
      .map((part) => part.trim())
      .filter((id) => SINGLE_CITATION_ID_RE.test(id));
    if (ids.length === 0) {
      return `[${group}]`;
    }
    return ids.map((id) => `[${id}](${EVIDENCE_HREF_PREFIX}${id})`).join(" ");
  });
}

function linkifyLineOutsideInlineCode(line: string): string {
  // Split around inline code spans (`...`) so code examples remain untouched.
  const parts = line.split(/(`[^`]*`)/g);
  return parts
    .map((part, idx) => (idx % 2 === 1 ? part : replaceCitationsInPlainSegment(part)))
    .join("");
}

/**
 * Converts inline citations like [E1] and [E1, E2] in Markdown into safe internal
 * Markdown links ([E1](#evidence-E1)) while preserving fenced code blocks, inline code,
 * and already-linked Markdown brackets.
 */
export function linkifyCitationsInMarkdown(markdown: string): string {
  const lines = markdown.split("\n");
  let insideFence = false;

  return lines
    .map((line) => {
      if (/^\s*```/.test(line)) {
        insideFence = !insideFence;
        return line;
      }
      if (insideFence) {
        return line;
      }
      return linkifyLineOutsideInlineCode(line);
    })
    .join("\n");
}

/**
 * Resolves the report Markdown from ResearchResponse, building a deterministic fallback
 * matching backend ResearchReport.to_markdown() if result.markdown is absent.
 */
export function resolveReportMarkdown(result: ResearchResponse): string {
  if (result.markdown && result.markdown.trim()) {
    return result.markdown;
  }

  const evidenceMap = new Map(result.evidence.map((ev) => [ev.evidence_id, ev]));
  const { report } = result;
  const lines: string[] = [
    `# Research Report: ${report.query}`,
    "",
    "## Executive Summary",
    report.executive_summary,
    "",
  ];

  if (report.key_findings && report.key_findings.length > 0) {
    lines.push("## Key Findings");
    for (const finding of report.key_findings) {
      lines.push(`- ${finding.claim} [${finding.evidence_id}]`);
    }
    lines.push("");
  }

  lines.push("## Analysis", report.analysis, "");

  if (report.contradictions && report.contradictions.length > 0) {
    lines.push("## Contradictions & Gaps");
    for (const item of report.contradictions) {
      lines.push(`- ${item}`);
    }
    lines.push("");
  }

  if (report.limitations && report.limitations.length > 0) {
    lines.push("## Limitations");
    for (const item of report.limitations) {
      lines.push(`- ${item}`);
    }
    lines.push("");
  }

  if (report.cited_evidence_ids && report.cited_evidence_ids.length > 0) {
    lines.push("## Sources");
    for (const evidenceId of report.cited_evidence_ids) {
      const ev = evidenceMap.get(evidenceId);
      if (ev) {
        const ref = ev.url || ev.origin_id;
        lines.push(`- **[${evidenceId}]** ${ev.title} (${ev.source_type}, ${ref})`);
      } else {
        lines.push(`- **[${evidenceId}]**`);
      }
    }
    lines.push("");
  }

  lines.push(`*${report.generated_by_ai_notice || CANONICAL_ART50_NOTICE}*`);
  return lines.join("\n");
}
