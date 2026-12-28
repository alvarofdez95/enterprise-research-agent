"""Data models for document ingestion, hybrid retrieval, and verifiable GDPR erasure."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from enterprise_research_agent.schemas.research import SourceTrustLevel

IngestionJobStatus = Literal["pending", "processing", "completed", "failed"]


class Document(BaseModel):
    """Raw document before chunking and vector indexing."""

    doc_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    tenant_id: str | None = None
    data_subject_id: str | None = None
    trust_level: SourceTrustLevel = "internal_unverified"
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)

    @field_validator("doc_id", "title", "content")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be blank.")
        return stripped


class DocumentChunk(BaseModel):
    """Indexed text chunk inheriting full tenant, privacy, trust, and provenance metadata."""

    chunk_id: str = Field(min_length=1)
    doc_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    chunk_index: int = Field(ge=0)
    section: str | None = None
    page: int | None = Field(default=None, ge=1)
    tenant_id: str | None = None
    data_subject_id: str | None = None
    trust_level: SourceTrustLevel = "internal_unverified"
    metadata: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ScoredChunk(BaseModel):
    """Retrieved chunk paired with RRF, vector, lexical, and optional rerank scores."""

    chunk: DocumentChunk
    score: float
    vector_score: float = 0.0
    lexical_score: float = 0.0
    rerank_score: float | None = None


class ErasureRecord(BaseModel):
    """Auditable receipt for GDPR Art. 17 right-to-erasure execution (Art. 30 record)."""

    data_subject_id: str = Field(min_length=1)
    tenant_id: str | None = None
    deleted_chunk_ids: list[str] = Field(default_factory=list)
    index_compacted: bool = True
    verified_absent: bool = True
    erased_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DocumentSummary(BaseModel):
    """Aggregated document metadata returned by GET /documents."""

    doc_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    tenant_id: str | None = None
    data_subject_id: str | None = None
    trust_level: SourceTrustLevel = "internal_unverified"
    chunk_count: int = Field(ge=0)
    source_file: str | None = None


class DocumentIngestionJob(BaseModel):
    """Background ingestion job state returned by POST /documents and GET /documents/jobs/{id}."""

    job_id: str = Field(min_length=1)
    doc_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    tenant_id: str | None = None
    data_subject_id: str | None = None
    status: IngestionJobStatus = "pending"
    chunks_indexed: int = Field(default=0, ge=0)
    error: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    completed_at: datetime | None = None
