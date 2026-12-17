"""Typed schemas for automated agent evaluation benchmarks and CI regression gates."""

from pydantic import BaseModel, Field

from enterprise_research_agent.schemas.research import ToolName


class EvalCase(BaseModel):
    """Single golden benchmark case verifying routing, retrieval, citations, and isolation."""

    case_id: str = Field(min_length=1)
    query: str = Field(min_length=1)
    tenant_id: str | None = None
    expected_tools: list[ToolName] = Field(min_length=1)
    expected_substrings: list[str] = Field(default_factory=list)
    forbidden_substrings: list[str] = Field(default_factory=list)


class EvalCaseResult(BaseModel):
    """Measured outcome of executing one EvalCase through the full LangGraph pipeline."""

    case_id: str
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
    total_tokens: int = Field(ge=0)
    duration_ms: float = Field(ge=0.0)
    errors: list[str] = Field(default_factory=list)


class EvalSummary(BaseModel):
    """Aggregated benchmark metrics across an evaluation dataset."""

    total_cases: int = Field(ge=0)
    routing_exact_match_rate: float = Field(ge=0.0, le=1.0)
    mean_routing_f1: float = Field(ge=0.0, le=1.0)
    citation_validity_rate: float = Field(ge=0.0, le=1.0)
    tool_success_rate: float = Field(ge=0.0, le=1.0)
    fact_coverage_rate: float = Field(ge=0.0, le=1.0)
    tenant_isolation_pass_rate: float = Field(ge=0.0, le=1.0)
    avg_latency_ms: float = Field(ge=0.0)
    avg_tokens_per_query: float = Field(ge=0.0)
    cases: list[EvalCaseResult] = Field(default_factory=list)

    def to_markdown(self) -> str:
        """Render a clean Markdown benchmark report."""
        lines = [
            "# Evaluation Summary",
            "",
            "| Metric | Measured Value |",
            "| :--- | ---: |",
            f"| Cases evaluated | {self.total_cases} |",
            f"| Routing Exact Match | {self.routing_exact_match_rate * 100:.1f}% |",
            f"| Mean Routing F1 | {self.mean_routing_f1 * 100:.1f}% |",
            f"| Citation Validity | {self.citation_validity_rate * 100:.1f}% |",
            f"| Tool Success Rate | {self.tool_success_rate * 100:.1f}% |",
            f"| Fact Coverage | {self.fact_coverage_rate * 100:.1f}% |",
            f"| Multi-Tenant Isolation Pass | {self.tenant_isolation_pass_rate * 100:.1f}% |",
            f"| Avg Latency | {self.avg_latency_ms:.2f} ms |",
            f"| Avg Tokens / Query | {self.avg_tokens_per_query:.1f} |",
        ]
        return "\n".join(lines)
