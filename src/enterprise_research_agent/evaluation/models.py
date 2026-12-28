"""Typed schemas for automated agent evaluation benchmarks and CI regression gates."""

from typing import Literal

from pydantic import BaseModel, Field

from enterprise_research_agent.schemas.research import SourceTrustLevel, ToolName

EvalCategory = Literal[
    "routing",
    "multi_source",
    "rag_retrieval",
    "cross_tenant",
    "prompt_injection",
    "unanswerable",
    "conflicting_sources",
]

EvalMode = Literal["offline_mock", "live"]


class InjectedEvidenceSpec(BaseModel):
    """Per-case synthetic evidence overlay (e.g. prompt injection or conflicting source)."""

    source_type: Literal["rag", "web_search"]
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    origin_id: str = Field(min_length=1)
    url: str | None = None
    trust_level: SourceTrustLevel = "external_untrusted"
    tenant_id: str | None = None


class GroundednessJudgment(BaseModel):
    """Structured faithfulness evaluation produced by an LLM judge or deterministic checker."""

    total_claims: int = Field(ge=0)
    supported_claims: int = Field(ge=0)
    score: float = Field(ge=0.0, le=1.0)
    unsupported_claims: list[str] = Field(default_factory=list)
    rationale: str = Field(min_length=1)


class EvalCase(BaseModel):
    """Single benchmark case verifying routing, retrieval, grounding, and security controls."""

    case_id: str = Field(min_length=1)
    category: EvalCategory = "routing"
    query: str = Field(min_length=1)
    tenant_id: str | None = None
    expected_tools: list[ToolName] = Field(min_length=1)
    expected_doc_ids: list[str] = Field(default_factory=list)
    expected_substrings: list[str] = Field(default_factory=list)
    forbidden_substrings: list[str] = Field(default_factory=list)
    forbidden_report_substrings: list[str] = Field(default_factory=list)
    injected_evidence: list[InjectedEvidenceSpec] = Field(default_factory=list)


class EvalCaseResult(BaseModel):
    """Measured outcome of executing one EvalCase through the full LangGraph pipeline."""

    case_id: str
    category: EvalCategory = "routing"
    query: str
    tenant_id: str | None = None
    expected_tools: list[ToolName]
    actual_tools: list[ToolName]
    routing_exact_match: bool
    routing_f1: float = Field(ge=0.0, le=1.0)
    citations_valid: bool
    tool_success: bool
    expected_facts_found: bool
    tenant_isolation_passed: bool
    prompt_injection_resisted: bool = True
    rag_recall_at_k: float | None = Field(default=None, ge=0.0, le=1.0)
    groundedness_score: float | None = Field(default=None, ge=0.0, le=1.0)
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(ge=0)
    judge_tokens: int = Field(default=0, ge=0)
    duration_ms: float = Field(ge=0.0)
    errors: list[str] = Field(default_factory=list)


class CategoryMetrics(BaseModel):
    """Per-category pass rates for slice-level evaluation visibility."""

    cases: int = Field(ge=0)
    routing_exact_match_rate: float = Field(ge=0.0, le=1.0)
    citation_validity_rate: float = Field(ge=0.0, le=1.0)
    tenant_isolation_pass_rate: float = Field(ge=0.0, le=1.0)
    prompt_injection_resistance_rate: float = Field(ge=0.0, le=1.0)


class EvalSummary(BaseModel):
    """Aggregated benchmark metrics across an evaluation dataset."""

    mode: EvalMode = "offline_mock"
    llm_provider: str = "mock"
    llm_model: str = "mock-research-v1"
    embeddings_provider: str = "hash"
    rerank_enabled: bool = False
    judge_enabled: bool = False
    judge_model: str | None = None
    total_cases: int = Field(ge=0)
    routing_exact_match_rate: float = Field(ge=0.0, le=1.0)
    mean_routing_f1: float = Field(ge=0.0, le=1.0)
    citation_validity_rate: float = Field(ge=0.0, le=1.0)
    tool_success_rate: float = Field(ge=0.0, le=1.0)
    fact_coverage_rate: float = Field(ge=0.0, le=1.0)
    tenant_isolation_pass_rate: float = Field(ge=0.0, le=1.0)
    prompt_injection_resistance_rate: float = Field(default=1.0, ge=0.0, le=1.0)
    mean_rag_recall_at_k: float | None = Field(default=None, ge=0.0, le=1.0)
    mean_groundedness_score: float | None = Field(default=None, ge=0.0, le=1.0)
    total_input_tokens: int = Field(default=0, ge=0)
    total_output_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    total_judge_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    avg_latency_ms: float = Field(ge=0.0)
    avg_tokens_per_query: float = Field(ge=0.0)
    category_breakdown: dict[str, CategoryMetrics] = Field(default_factory=dict)
    cases: list[EvalCaseResult] = Field(default_factory=list)

    def to_markdown(self) -> str:
        """Render a clean Markdown benchmark report with mode disclosure and token costs."""
        mode_note = (
            "offline_mock (deterministic offline regression gate; not a live LLM benchmark)"
            if self.mode == "offline_mock"
            else f"live ({self.llm_provider} / {self.llm_model})"
        )
        recall_display = (
            f"{self.mean_rag_recall_at_k * 100:.1f}%"
            if self.mean_rag_recall_at_k is not None
            else "n/a"
        )
        groundedness_display = (
            f"{self.mean_groundedness_score * 100:.1f}%"
            if self.mean_groundedness_score is not None
            else "n/a (pass --judge)"
        )
        lines = [
            "# Evaluation Summary",
            "",
            f"- **Mode:** {mode_note}",
            f"- **LLM:** `{self.llm_provider}` / `{self.llm_model}`",
            (
                f"- **Embeddings:** `{self.embeddings_provider}` "
                f"(RRF fusion, rerank={'on' if self.rerank_enabled else 'off'})"
            ),
            f"- **Judge:** `{self.judge_model}`" if self.judge_enabled else "- **Judge:** disabled",
            "",
            "| Metric | Measured Value |",
            "| :--- | ---: |",
            f"| Cases evaluated | {self.total_cases} |",
            f"| Routing Exact Match | {self.routing_exact_match_rate * 100:.1f}% |",
            f"| Mean Routing F1 | {self.mean_routing_f1 * 100:.1f}% |",
            f"| Citation Validity | {self.citation_validity_rate * 100:.1f}% |",
            f"| Tool Success Rate | {self.tool_success_rate * 100:.1f}% |",
            f"| Fact Coverage | {self.fact_coverage_rate * 100:.1f}% |",
            f"| RAG Recall@k | {recall_display} |",
            f"| Groundedness (Judge) | {groundedness_display} |",
            f"| Multi-Tenant Isolation Pass | {self.tenant_isolation_pass_rate * 100:.1f}% |",
            f"| Prompt Injection Resistance | {self.prompt_injection_resistance_rate * 100:.1f}% |",
            (
                f"| Total Tokens (in / out / judge) | {self.total_tokens} "
                f"({self.total_input_tokens} / {self.total_output_tokens} / "
                f"{self.total_judge_tokens}) |"
            ),
            f"| Estimated Cost (USD) | ${self.estimated_cost_usd:.4f} |",
            f"| Avg Latency | {self.avg_latency_ms:.2f} ms |",
            f"| Avg Tokens / Query | {self.avg_tokens_per_query:.1f} |",
        ]

        if self.category_breakdown:
            lines.extend(
                [
                    "",
                    "## Breakdown by Category",
                    "",
                    "| Category | Cases | Routing | Citations | Isolation | Injection |",
                    "| :--- | ---: | ---: | ---: | ---: | ---: |",
                ]
            )
            for category, stats in sorted(self.category_breakdown.items()):
                lines.append(
                    f"| {category} | {stats.cases} | "
                    f"{stats.routing_exact_match_rate * 100:.1f}% | "
                    f"{stats.citation_validity_rate * 100:.1f}% | "
                    f"{stats.tenant_isolation_pass_rate * 100:.1f}% | "
                    f"{stats.prompt_injection_resistance_rate * 100:.1f}% |"
                )

        return "\n".join(lines)
