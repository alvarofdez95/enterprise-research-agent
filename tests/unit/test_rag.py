"""Unit tests for RAG ingestion, hybrid retrieval, multi-tenant isolation, and GDPR erasure."""

import builtins
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from enterprise_research_agent.llm.errors import (
    LLMConfigurationError,
    LLMProviderDependencyError,
)
from enterprise_research_agent.rag import (
    Document,
    DocumentChunk,
    HashEmbeddings,
    InMemoryHybridStore,
    OpenAIEmbeddings,
    PgVectorStore,
    RAGRetriever,
    chunk_document,
    load_documents_from_dir,
    parse_markdown_document,
)
from enterprise_research_agent.tools import RAGResearchTool

SAMPLE_DOCS_DIR = Path(__file__).resolve().parents[2] / "data" / "documents"


def test_load_sample_documents_parses_frontmatter_metadata() -> None:
    docs = load_documents_from_dir(SAMPLE_DOCS_DIR)
    by_id = {doc.doc_id: doc for doc in docs}

    assert set(by_id) == {
        "acme_client_onboarding",
        "beta_tenant_confidential",
        "eu_ai_act_internal_policy",
        "q4_2025_sales_memo",
    }
    assert by_id["acme_client_onboarding"].tenant_id == "acme"
    assert by_id["acme_client_onboarding"].data_subject_id == "subject-maria-garcia"
    assert by_id["beta_tenant_confidential"].tenant_id == "beta-corp"
    assert by_id["eu_ai_act_internal_policy"].tenant_id is None
    assert by_id["eu_ai_act_internal_policy"].trust_level == "verified_internal"


def test_parse_markdown_document_rejects_invalid_trust_level(tmp_path: Path) -> None:
    bad_file = tmp_path / "bad.md"
    bad_file.write_text("---\ntrust_level: unknown_tier\n---\nHello", encoding="utf-8")

    with pytest.raises(ValueError, match="Unsupported trust_level"):
        parse_markdown_document(bad_file)


def test_chunk_document_splits_long_text_and_preserves_metadata() -> None:
    long_paragraph = "Sentence about compliance and vector indexing. " * 20
    doc = Document(
        doc_id="policy-long",
        title="Long Compliance Policy",
        content=f"Intro paragraph.\n\n{long_paragraph}\n\nClosing paragraph.",
        tenant_id="acme",
        data_subject_id="subject-1",
        trust_level="verified_internal",
        metadata={"department": "legal"},
    )

    chunks = chunk_document(doc, chunk_size=220, chunk_overlap=40)

    assert len(chunks) >= 4
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert all(c.tenant_id == "acme" for c in chunks)
    assert all(c.data_subject_id == "subject-1" for c in chunks)
    assert all(c.trust_level == "verified_internal" for c in chunks)
    assert all(c.metadata["department"] == "legal" for c in chunks)


async def test_rag_enforces_strict_multi_tenant_isolation() -> None:
    retriever = RAGRetriever()
    indexed = await retriever.ingest_directory(SAMPLE_DOCS_DIR)
    assert indexed >= 4

    # Beta Corp's confidential M&A doc must NEVER appear for ACME or unscoped sessions.
    acme_hits = await retriever.retrieve(
        "Project Horizon German robotics acquisition 18.5M EUR",
        top_k=5,
        tenant_id="acme",
    )
    assert all(hit.chunk.doc_id != "beta_tenant_confidential" for hit in acme_hits)

    unscoped_hits = await retriever.retrieve(
        "Project Horizon German robotics acquisition",
        top_k=5,
        tenant_id=None,
    )
    assert all(hit.chunk.tenant_id is None for hit in unscoped_hits)

    # Beta Corp itself can retrieve its own confidential roadmap as top hit.
    beta_hits = await retriever.retrieve(
        "Project Horizon German robotics acquisition",
        top_k=3,
        tenant_id="beta-corp",
    )
    assert beta_hits
    assert beta_hits[0].chunk.doc_id == "beta_tenant_confidential"


async def test_rag_verifiable_gdpr_art17_erasure_removes_chunks_and_vectors() -> None:
    store = InMemoryHybridStore()
    retriever = RAGRetriever(store=store)
    await retriever.ingest_directory(SAMPLE_DOCS_DIR)

    before_hits = await retriever.retrieve(
        "Maria Garcia CNC machinery onboarding",
        top_k=3,
        tenant_id="acme",
    )
    assert any(h.chunk.data_subject_id == "subject-maria-garcia" for h in before_hits)

    receipt = await retriever.erase_data_subject("subject-maria-garcia", tenant_id="acme")
    assert len(receipt.deleted_chunk_ids) >= 1
    assert receipt.index_compacted is True
    assert receipt.verified_absent is True
    assert len(store.erasure_audit_log) == 1

    after_hits = await retriever.retrieve(
        "Maria Garcia CNC machinery onboarding",
        top_k=5,
        tenant_id="acme",
    )
    assert all(h.chunk.data_subject_id != "subject-maria-garcia" for h in after_hits)
    # Shared corporate documents remain intact after erasing a single subject.
    assert any(h.chunk.doc_id == "q4_2025_sales_memo" for h in after_hits)


async def test_rag_research_tool_auto_ingests_and_returns_evidence() -> None:
    tool = RAGResearchTool(top_k=2, documents_dir=SAMPLE_DOCS_DIR)
    evidence = await tool.run(
        "EU AI Act Art. 50 transparency and GDPR vector erasure",
        tenant_id="acme",
    )

    assert len(evidence) == 2
    assert evidence[0].source_type == "rag"
    assert evidence[0].origin_id.startswith("doc:eu_ai_act_internal_policy")
    assert evidence[0].trust_level == "verified_internal"


async def test_openai_embeddings_adapter_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeEmbeddingsAPI:
        async def create(self, *, model: str, input: list[str]) -> Any:
            del model
            return SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2]) for _ in input])

    adapter = OpenAIEmbeddings(
        client=SimpleNamespace(embeddings=_FakeEmbeddingsAPI()),
        dimensions=2,
    )
    vectors = await adapter.embed_texts(["hello", "world"])
    assert vectors == [[0.1, 0.2], [0.1, 0.2]]
    assert await adapter.embed_texts([]) == []

    with pytest.raises(LLMConfigurationError):
        OpenAIEmbeddings(api_key=None)

    real_import = builtins.__import__

    def _block_openai(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "openai":
            raise ImportError("blocked openai")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_openai)
    with pytest.raises(LLMProviderDependencyError, match="uv sync --extra openai"):
        OpenAIEmbeddings(api_key="sk-test")


async def test_pgvector_store_executes_tenant_sql_and_reindex_erasure() -> None:
    executed: list[tuple[str, Any]] = []

    class _FakeCursor:
        def __init__(self) -> None:
            self._last_sql = ""

        def __enter__(self) -> "_FakeCursor":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: Any = None) -> None:
            self._last_sql = sql
            executed.append((sql.strip(), params))

        def fetchall(self) -> list[tuple[Any, ...]]:
            if "RETURNING chunk_id" in self._last_sql:
                return [("doc1#chunk-0",)]
            return [
                (
                    "doc1#chunk-0",
                    "doc1",
                    "Policy",
                    "GDPR compliance text",
                    0,
                    "acme",
                    "subject-1",
                    "verified_internal",
                    {"department": "legal"},
                    0.92,
                )
            ]

        def fetchone(self) -> tuple[int]:
            return (0,)

    class _FakeConnection:
        def __init__(self) -> None:
            self.commits = 0

        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def commit(self) -> None:
            self.commits += 1

    conn = _FakeConnection()
    store = PgVectorStore(dimensions=16, connection=conn)
    store.ensure_schema()

    embedder = HashEmbeddings(dimensions=16)
    chunk = DocumentChunk(
        chunk_id="doc1#chunk-0",
        doc_id="doc1",
        title="Policy",
        content="GDPR compliance text",
        chunk_index=0,
        tenant_id="acme",
        data_subject_id="subject-1",
        trust_level="verified_internal",
    )
    vecs = await embedder.embed_texts([chunk.content])
    assert await store.upsert([chunk], vecs) == 1

    results = await store.search("GDPR", vecs[0], top_k=3, tenant_id="acme")
    assert len(results) == 1
    assert results[0].chunk.tenant_id == "acme"
    assert results[0].score == 0.92

    receipt = await store.erase_by_data_subject("subject-1", tenant_id="acme")
    assert receipt.deleted_chunk_ids == ["doc1#chunk-0"]
    assert receipt.index_compacted is True
    assert receipt.verified_absent is True
    assert any("REINDEX INDEX idx_document_chunks_hnsw" in sql for sql, _ in executed)
    assert conn.commits == 3
