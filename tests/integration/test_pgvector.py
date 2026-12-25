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
    acme_docs = await retriever.list_documents(tenant_id="acme")
    assert any(doc.doc_id == "acme_client_onboarding" for doc in acme_docs)
    assert all(doc.doc_id != "beta_tenant_confidential" for doc in acme_docs)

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


@pytest.mark.pgvector
@pytest.mark.skipif(
    not os.getenv("DATABASE_URL"),
    reason="DATABASE_URL is not set; skipping live Postgres run store integration test.",
)
async def test_postgres_run_store_isolation_retention_and_gdpr_erasure() -> None:
    from datetime import UTC, datetime, timedelta

    from enterprise_research_agent.graph import run_research
    from enterprise_research_agent.storage import PostgresRunStore

    pytest.importorskip("psycopg")
    store = PostgresRunStore(database_url=os.environ["DATABASE_URL"])
    store.ensure_schema()

    # Use in-memory RAG to build deterministic run fixtures independent of prior pgvector erasures.
    memory_settings = Settings(retriever_backend="memory")
    acme_run = await run_research(
        "Review ACME onboarding documents for Maria Garcia",
        settings=memory_settings,
        tenant_id="acme",
        run_id="pg-acme-maria",
    )
    assert any(ev.data_subject_id == "subject-maria-garcia" for ev in acme_run.evidence)

    beta_run = await run_research(
        "Check internal documents on Project Horizon",
        settings=memory_settings,
        tenant_id="beta-corp",
        run_id="pg-beta-horizon",
    )
    now = datetime.now(UTC)
    store.save_run(acme_run, tenant_id="acme", created_at=now - timedelta(days=5))
    store.save_run(beta_run, tenant_id="beta-corp", created_at=now - timedelta(days=60))

    assert store.get_run("pg-beta-horizon", tenant_id="acme") is None
    assert store.get_run("pg-acme-maria", tenant_id="acme") is not None

    purged = store.purge_expired(retention_days=30, now=now)
    assert purged >= 1
    assert store.get_run("pg-beta-horizon", tenant_id="beta-corp") is None

    receipt = store.erase_by_data_subject("subject-maria-garcia", tenant_id="acme")
    assert "pg-acme-maria" in receipt.deleted_run_ids
    assert receipt.verified_absent is True
    assert store.get_run("pg-acme-maria", tenant_id="acme") is None
