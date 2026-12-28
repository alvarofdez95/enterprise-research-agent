"""HTTP request and response models for the FastAPI interface."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from enterprise_research_agent.observability.audit import AuditEvent
from enterprise_research_agent.rag.models import (
    DocumentIngestionJob,
    DocumentSummary,
    ErasureRecord,
)
from enterprise_research_agent.schemas.research import (
    Evidence,
    ResearchDepth,
    ResearchPlan,
    ResearchReport,
)
from enterprise_research_agent.services.citations import CitationValidationResult
from enterprise_research_agent.storage.runs import RunStatus, StoredRunSummary


class ResearchRequest(BaseModel):
    """Input payload for POST /research."""

    query: str = Field(min_length=1, max_length=2000)
    tenant_id: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Optional tenant override allowed only for admin tokens. "
            "Non-admin tokens derive tenant_id strictly from Bearer credentials."
        ),
    )
    conversation_id: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Optional tenant-scoped conversation identifier enabling multi-turn follow-up memory."
        ),
    )
    depth: ResearchDepth = Field(
        default="standard",
        description=(
            "Research execution depth: 'standard' executes a single pass; 'deep' decomposes "
            "sub-questions and runs a bounded follow-up round when limitations are detected."
        ),
    )
    include_markdown: bool = True
    include_audit_trail: bool = True

    @field_validator("conversation_id")
    @classmethod
    def _normalize_conversation_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    @field_validator("query")
    @classmethod
    def _strip_query(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("query cannot be blank.")
        return stripped


class ResearchResponse(BaseModel):
    """Structured response returned by POST /research."""

    run_id: str
    trace_id: str | None = None
    conversation_id: str | None = None
    depth: ResearchDepth = "standard"
    rounds_executed: int = Field(default=1, ge=1)
    query: str
    plan: ResearchPlan
    evidence: list[Evidence]
    report: ResearchReport
    citation_validation: CitationValidationResult
    total_tokens: int
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    steps_executed: int
    tool_calls_executed: int = 0
    total_duration_ms: float
    errors: list[str] = Field(default_factory=list)
    markdown: str | None = None
    audit_trail: list[AuditEvent] = Field(default_factory=list)


class HealthResponse(BaseModel):
    """Minimal public liveness response returned by GET /health."""

    status: Literal["ok"] = "ok"
    version: str


class ReadinessCheck(BaseModel):
    """Status of a single runtime dependency checked by GET /ready."""

    status: Literal["ok", "error"]
    detail: str | None = None


class ReadinessResponse(BaseModel):
    """Readiness probe returned by GET /ready checking LLM, database, and MCP."""

    status: Literal["ready", "not_ready"]
    version: str
    checks: dict[str, ReadinessCheck]


class AdminConfigResponse(BaseModel):
    """Authenticated admin-only redacted configuration snapshot."""

    version: str
    config: dict[str, object]


class GraphStructureResponse(BaseModel):
    """Live compiled LangGraph topology returned by GET /graph."""

    nodes: list[str]
    edges: list[tuple[str, str]]
    mermaid: str


class ErrorDetail(BaseModel):
    """Structured error body returned uniformly across all HTTP error responses."""

    code: str = Field(min_length=1)
    message: str = Field(min_length=1)
    run_id: str = Field(min_length=1)


class ErrorResponse(BaseModel):
    """Top-level HTTP error envelope: {"error": {"code", "message", "run_id"}}."""

    error: ErrorDetail


class PaginatedRunsResponse(BaseModel):
    """Paginated run history list returned by GET /runs."""

    items: list[StoredRunSummary] = Field(default_factory=list)
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class RunDetailResponse(ResearchResponse):
    """Persisted run detail returned by GET /runs/{run_id}."""

    tenant_id: str | None = None
    status: RunStatus = "ok"
    created_at: datetime


class RunDeleteResponse(BaseModel):
    """Confirmation returned by DELETE /runs/{run_id}."""

    deleted: bool = True
    run_id: str


class RunAuditResponse(BaseModel):
    """Audit trail returned by GET /runs/{run_id}/audit."""

    run_id: str
    tenant_id: str | None = None
    audit_trail: list[AuditEvent] = Field(default_factory=list)


class DocumentListResponse(BaseModel):
    """Tenant-visible RAG documents returned by GET /documents."""

    items: list[DocumentSummary] = Field(default_factory=list)
    total: int = Field(ge=0)


class DocumentDeleteResponse(BaseModel):
    """Confirmation returned by DELETE /documents/{doc_id}."""

    deleted: bool = True
    doc_id: str
    deleted_chunk_ids: list[str] = Field(default_factory=list)


class GDPRErasureRequest(BaseModel):
    """Request payload for POST /gdpr/erasure (GDPR Art. 17)."""

    data_subject_id: str = Field(min_length=1, max_length=256)
    tenant_id: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Optional tenant override allowed only for admin tokens. "
            "Non-admin tokens scope erasure strictly to their Bearer tenant_id."
        ),
    )

    @field_validator("data_subject_id")
    @classmethod
    def _strip_subject_id(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("data_subject_id cannot be blank.")
        return stripped


class GDPRErasureResponse(ErasureRecord):
    """Unified Art. 17 erasure receipt covering both RAG vector store and persisted run history."""

    deleted_run_ids: list[str] = Field(default_factory=list)
    runs_verified_absent: bool = True


__all__ = [
    "AdminConfigResponse",
    "DocumentDeleteResponse",
    "DocumentIngestionJob",
    "DocumentListResponse",
    "ErrorDetail",
    "ErrorResponse",
    "GDPRErasureRequest",
    "GDPRErasureResponse",
    "GraphStructureResponse",
    "HealthResponse",
    "PaginatedRunsResponse",
    "ReadinessCheck",
    "ReadinessResponse",
    "ResearchRequest",
    "ResearchResponse",
    "RunAuditResponse",
    "RunDeleteResponse",
    "RunDetailResponse",
]
