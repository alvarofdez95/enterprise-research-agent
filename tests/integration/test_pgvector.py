"""Integration tests for PostgreSQL + pgvector ingestion, search, and GDPR erasure."""

import os
from pathlib import Path

import pytest
from pydantic import SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.rag.__main__ import run_ingestion
from enterprise_research_agent.tools.registry import create_rag_retriever

SAMPLE_DOCS_DIR = Path(__file__).resolve().parents[2] / "data" / "documents"


@pytest.mark.pgvector
@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL is not set; skipping live pgvector integration test.",
)
async def test_pgvector_ingest_query_and_gdpr_erasure_end_to_end() -> None:
    pytest.importorskip("psycopg")
    database_url = os.environ["DATABASE_URL"]
    settings = Settings(
        retriever_backend="pgvector",
        database_url=SecretStr(database_url),
    )

    summary = await run_ingestion(
        SAMPLE_DOCS_DIR,
        reset=True,
        settings=settings,
    )
    assert summary.backend == "pgvector"
    assert summary.documents_loaded == 4
    assert summary.chunks_indexed >= 4
    assert summary.total_chunks == summary.chunks_indexed

    retriever = create_rag_retriever(settings)
    assert await retriever.count_chunks() == summary.chunks_indexed

    acme_hits = await retriever.retrieve(
        "Maria Garcia CNC machinery onboarding",
        top_k=5,
        tenant_id="acme",
    )
    assert any(hit.chunk.data_subject_id == "subject-maria-garcia" for hit in acme_hits)
    assert all(hit.chunk.doc_id != "beta_tenant_confidential" for hit in acme_hits)

    beta_hits = await retriever.retrieve(
        "Project Horizon German robotics acquisition",
        top_k=5,
        tenant_id="beta-corp",
    )
    assert any(hit.chunk.doc_id == "beta_tenant_confidential" for hit in beta_hits)

    receipt = await retriever.erase_data_subject("subject-maria-garcia", tenant_id="acme")
    assert len(receipt.deleted_chunk_ids) >= 1
    assert receipt.index_compacted is True
    assert receipt.verified_absent is True

    after_erasure_hits = await retriever.retrieve(
        "Maria Garcia CNC machinery onboarding",
        top_k=5,
        tenant_id="acme",
    )
    assert all(hit.chunk.data_subject_id != "subject-maria-garcia" for hit in after_erasure_hits)
    assert any(hit.chunk.doc_id == "q4_2025_sales_memo" for hit in after_erasure_hits)
