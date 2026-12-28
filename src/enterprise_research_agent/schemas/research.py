"""Core research domain schemas with provenance, privacy, and trust metadata."""

import re
from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

TOOL_NAME_PATTERN = r"^[a-z][a-z0-9_-]{1,63}$"
BUILTIN_TOOL_NAMES: frozenset[str] = frozenset(
    {"web_search", "sql_query", "rag", "mcp", "confluence"}
)
ToolName = Annotated[str, Field(pattern=TOOL_NAME_PATTERN)]
ResearchDepth = Literal["standard", "deep"]
SourceTrustLevel = Literal["verified_internal", "internal_unverified", "external_untrusted"]

EVIDENCE_ID_PATTERN = r"^E[1-9]\d*$"
_EVIDENCE_ID_RE = re.compile(EVIDENCE_ID_PATTERN)

DEFAULT_AI_TRANSPARENCY_NOTICE = (
    "AI-assisted research output (EU AI Act Art. 50 notice). "
    "Verify cited sources before high-impact decisions."
)


class Evidence(BaseModel):
    """Normalized piece of evidence retrieved from any supported source."""

    evidence_id: str = Field(pattern=EVIDENCE_ID_PATTERN)
    source_type: ToolName
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    origin_id: str = Field(min_length=1)
    url: str | None = None
    trust_level: SourceTrustLevel = "internal_unverified"
    tenant_id: str | None = None
    data_subject_id: str | None = None
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator("title", "content", "origin_id")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @model_validator(mode="after")
    def _validate_web_url(self) -> "Evidence":
        if self.source_type == "web_search" and (
            self.url is None or not self.url.startswith(("http://", "https://"))
        ):
            raise ValueError("Web evidence must include a valid http(s) URL.")
        return self


class ResearchPlan(BaseModel):
    """Structured routing decision selecting one or more sources to query."""

    query: str = Field(min_length=1)
    tools: list[ToolName] = Field(min_length=1)
    sub_queries: dict[ToolName, str] = Field(default_factory=dict)
    sub_questions: list[str] = Field(default_factory=list)
    reasoning: str = Field(min_length=1)

    @field_validator("query", "reasoning")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @field_validator("tools")
    @classmethod
    def _deduplicate_tools(cls, value: list[ToolName]) -> list[ToolName]:
        return list(dict.fromkeys(value))

    @field_validator("sub_questions")
    @classmethod
    def _clean_sub_questions(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in value:
            stripped = item.strip()
            if not stripped:
                continue
            key = stripped.lower()
            if key not in seen:
                seen.add(key)
                cleaned.append(stripped)
        return cleaned

    @model_validator(mode="after")
    def _validate_sub_queries(self) -> "ResearchPlan":
        invalid_keys = set(self.sub_queries) - set(self.tools)
        if invalid_keys:
            names = ", ".join(sorted(invalid_keys))
            raise ValueError(f"sub_queries contains unselected tools: {names}")
        return self


class Citation(BaseModel):
    """Single claim grounded in a specific evidence identifier."""

    evidence_id: str = Field(pattern=EVIDENCE_ID_PATTERN)
    claim: str = Field(min_length=1)

    @field_validator("claim")
    @classmethod
    def _strip_claim(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Citation claim cannot be blank.")
        return stripped


class ConversationTurn(BaseModel):
    """Compact auditable summary of a prior turn within a research conversation."""

    run_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    executive_summary: str = Field(min_length=1)
    tools_used: list[ToolName] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ResearchReport(BaseModel):
    """Final structured research report with verifiable citations and AI disclosure."""

    query: str = Field(min_length=1)
    executive_summary: str = Field(min_length=1)
    key_findings: list[Citation] = Field(default_factory=list)
    analysis: str = Field(min_length=1)
    contradictions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    cited_evidence_ids: list[str] = Field(default_factory=list)
    generated_by_ai_notice: str = DEFAULT_AI_TRANSPARENCY_NOTICE

    @field_validator("query", "executive_summary", "analysis")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped

    @model_validator(mode="after")
    def _normalize_cited_ids(self) -> "ResearchReport":
        merged: list[str] = []
        for evidence_id in [
            *self.cited_evidence_ids,
            *(finding.evidence_id for finding in self.key_findings),
        ]:
            if not _EVIDENCE_ID_RE.match(evidence_id):
                raise ValueError(f"Invalid evidence_id format: {evidence_id!r}")
            if evidence_id not in merged:
                merged.append(evidence_id)
        self.cited_evidence_ids = merged
        return self

    def with_canonical_ai_notice(self) -> "ResearchReport":
        """Return a report with the canonical EU AI Act Art. 50 notice enforced."""
        if self.generated_by_ai_notice == DEFAULT_AI_TRANSPARENCY_NOTICE:
            return self
        return self.model_copy(update={"generated_by_ai_notice": DEFAULT_AI_TRANSPARENCY_NOTICE})

    def to_markdown(self, evidence_map: dict[str, Evidence] | None = None) -> str:
        """Render the structured report as traceable Markdown."""
        lines: list[str] = [
            f"# Research Report: {self.query}",
            "",
            "## Executive Summary",
            self.executive_summary,
            "",
        ]

        if self.key_findings:
            lines.append("## Key Findings")
            for finding in self.key_findings:
                lines.append(f"- {finding.claim} [{finding.evidence_id}]")
            lines.append("")

        lines.extend(["## Analysis", self.analysis, ""])

        if self.contradictions:
            lines.append("## Contradictions & Gaps")
            for item in self.contradictions:
                lines.append(f"- {item}")
            lines.append("")

        if self.limitations:
            lines.append("## Limitations")
            for item in self.limitations:
                lines.append(f"- {item}")
            lines.append("")

        if self.cited_evidence_ids:
            lines.append("## Sources")
            for evidence_id in self.cited_evidence_ids:
                if evidence_map and evidence_id in evidence_map:
                    ev = evidence_map[evidence_id]
                    ref = ev.url or ev.origin_id
                    loc_parts: list[str] = []
                    section = ev.metadata.get("section")
                    if isinstance(section, str) and section.strip():
                        loc_parts.append(f"section: {section.strip()}")
                    page = ev.metadata.get("page")
                    if isinstance(page, int) and not isinstance(page, bool) and page >= 1:
                        loc_parts.append(f"p. {page}")
                    loc_suffix = f", {', '.join(loc_parts)}" if loc_parts else ""
                    lines.append(
                        f"- **[{evidence_id}]** {ev.title} ({ev.source_type}, {ref}{loc_suffix})"
                    )
                else:
                    lines.append(f"- **[{evidence_id}]**")
            lines.append("")

        lines.append(f"*{self.generated_by_ai_notice}*")
        return "\n".join(lines)
