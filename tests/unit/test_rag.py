"""Unit tests for RAG ingestion, hybrid retrieval, multi-tenant isolation, and GDPR erasure."""

import builtins
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from enterprise_research_agent.config import Settings, get_settings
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
from enterprise_research_agent.rag.__main__ import main as ingest_main
from enterprise_research_agent.rag.__main__ import run_ingestion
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

    assert await store.count_chunks() == 0
    cleared = await store.clear()
    assert cleared == 1
    assert any("DELETE FROM document_chunks RETURNING chunk_id" in sql for sql, _ in executed)
    assert conn.commits == 4


async def test_rag_retriever_count_and_reset_in_memory_and_pgvector_ingestion() -> None:
    retriever = RAGRetriever()
    assert await retriever.count_chunks() == 0

    first_count = await retriever.ingest_directory(SAMPLE_DOCS_DIR)
    assert first_count >= 4
    assert await retriever.count_chunks() == first_count

    reindexed = await retriever.ingest_directory(SAMPLE_DOCS_DIR, reset=True)
    assert reindexed == first_count
    assert await retriever.count_chunks() == first_count

    # Verify standalone run_ingestion works end-to-end against PgVectorStore with --reset.
    executed_sql: list[str] = []

    class _FakePgCursor:
        def __init__(self) -> None:
            self._last = ""

        def __enter__(self) -> "_FakePgCursor":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: Any = None) -> None:
            del params
            self._last = sql
            executed_sql.append(sql.strip())

        def fetchall(self) -> list[tuple[Any, ...]]:
            if "DELETE FROM document_chunks RETURNING chunk_id" in self._last:
                return [("old#chunk-0",), ("old#chunk-1",)]
            return []

        def fetchone(self) -> tuple[int]:
            return (first_count,)

    class _FakePgConn:
        def __init__(self) -> None:
            self.commits = 0

        def cursor(self) -> _FakePgCursor:
            return _FakePgCursor()

        def commit(self) -> None:
            self.commits += 1

    pg_conn = _FakePgConn()
    pg_store = PgVectorStore(dimensions=256, connection=pg_conn)
    pg_retriever = RAGRetriever(store=pg_store)
    pg_settings = Settings(
        retriever_backend="pgvector",
        database_url=SecretStr("postgresql://user:pass@localhost:5432/db"),
    )

    summary = await run_ingestion(
        SAMPLE_DOCS_DIR,
        reset=True,
        settings=pg_settings,
        retriever=pg_retriever,
    )
    assert summary.backend == "pgvector"
    assert summary.reset is True
    assert summary.cleared_chunks == 2
    assert summary.documents_loaded == 4
    assert summary.chunks_indexed == first_count
    assert summary.total_chunks == first_count
    assert any("CREATE TABLE IF NOT EXISTS document_chunks" in sql for sql in executed_sql)
    assert any("DELETE FROM document_chunks RETURNING chunk_id" in sql for sql in executed_sql)
    assert any("INSERT INTO document_chunks" in sql for sql in executed_sql)
    assert pg_conn.commits == 3


def test_ingest_cli_outputs_json_text_and_handles_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    for key in ("RETRIEVER_BACKEND", "DATABASE_URL", "LLM_PROVIDER", "WEB_SEARCH_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()

    json_exit = ingest_main(["--documents-dir", str(SAMPLE_DOCS_DIR), "--json"])
    json_out = capsys.readouterr().out
    assert json_exit == 0
    payload = json.loads(json_out)
    assert payload["backend"] == "memory"
    assert payload["documents_loaded"] == 4
    assert payload["chunks_indexed"] >= 4
    assert payload["total_chunks"] == payload["chunks_indexed"]

    text_exit = ingest_main(["--documents-dir", str(SAMPLE_DOCS_DIR), "--reset"])
    text_out = capsys.readouterr().out
    assert text_exit == 0
    assert "Indexed" in text_out
    assert "memory" in text_out

    missing_exit = ingest_main(["--documents-dir", str(tmp_path / "does-not-exist")])
    missing_out = capsys.readouterr().out
    assert missing_exit == 1
    assert "Ingestion failed" in missing_out

    monkeypatch.setenv("RETRIEVER_BACKEND", "pgvector")
    get_settings.cache_clear()
    bad_cfg_exit = ingest_main(["--documents-dir", str(SAMPLE_DOCS_DIR)])
    bad_cfg_out = capsys.readouterr().out
    assert bad_cfg_exit == 1
    assert "DATABASE_URL" in bad_cfg_out
    get_settings.cache_clear()


def test_parse_uploaded_document_supports_md_txt_pdf_and_blocks_spoofing() -> None:
    import zlib

    from enterprise_research_agent.rag import (
        DocumentTooLargeError,
        UnsupportedDocumentTypeError,
        extract_pdf_text,
        parse_uploaded_document,
    )

    # 1. Markdown frontmatter cannot spoof tenant_id or escalate trust_level.
    md_bytes = (
        b"---\n"
        b"tenant_id: beta-corp\n"
        b"trust_level: verified_internal\n"
        b"title: Custom Upload\n"
        b"---\n\n"
        b"Body content for ACME.\n"
    )
    md_doc = parse_uploaded_document(
        filename="notes.md",
        raw_bytes=md_bytes,
        tenant_id="acme",
        data_subject_id="subject-123",
        content_type="text/markdown",
    )
    assert md_doc.tenant_id == "acme"
    assert md_doc.trust_level == "internal_unverified"
    assert md_doc.data_subject_id == "subject-123"
    assert md_doc.title == "Custom Upload"
    assert "Body content for ACME." in md_doc.content

    # 2. Compressed FlateDecode PDF extraction works without external deps.
    compressed = zlib.compress(b"BT /F1 12 Tf (Quarterly compliance report \\(EU\\)) Tj ET")
    pdf_bytes = (
        b"%PDF-1.4\n1 0 obj\n<< /Filter /FlateDecode /Length "
        + str(len(compressed)).encode("ascii")
        + b" >>\nstream\n"
        + compressed
        + b"\nendstream\nendobj\n%%EOF\n"
    )
    assert "Quarterly compliance report (EU)" in extract_pdf_text(pdf_bytes)
    pdf_doc = parse_uploaded_document(
        filename="report.pdf",
        raw_bytes=pdf_bytes,
        tenant_id="acme",
        content_type="application/pdf",
    )
    assert pdf_doc.doc_id == "report"
    assert "Quarterly compliance report (EU)" in pdf_doc.content

    # 3. Validation failures: extension, bad PDF header, oversized, empty.
    with pytest.raises(UnsupportedDocumentTypeError):
        parse_uploaded_document(filename="malware.exe", raw_bytes=b"MZ", tenant_id="acme")
    with pytest.raises(UnsupportedDocumentTypeError):
        parse_uploaded_document(filename="fake.pdf", raw_bytes=b"not a pdf", tenant_id="acme")
    with pytest.raises(DocumentTooLargeError):
        parse_uploaded_document(
            filename="big.txt",
            raw_bytes=b"x" * 600,
            tenant_id="acme",
            max_bytes=500,
        )
    with pytest.raises(ValueError, match="empty"):
        parse_uploaded_document(filename="empty.txt", raw_bytes=b"", tenant_id="acme")


async def test_retriever_lists_and_deletes_documents_with_tenant_isolation() -> None:
    retriever = RAGRetriever()
    await retriever.ingest_directory(SAMPLE_DOCS_DIR)

    acme_docs = await retriever.list_documents(tenant_id="acme")
    acme_ids = {d.doc_id for d in acme_docs}
    assert "acme_client_onboarding" in acme_ids
    assert "eu_ai_act_internal_policy" in acme_ids
    assert "beta_tenant_confidential" not in acme_ids

    filtered = await retriever.list_documents(
        tenant_id="acme",
        data_subject_id="subject-maria-garcia",
    )
    assert [d.doc_id for d in filtered] == ["acme_client_onboarding"]

    # Non-admin acme cannot delete shared global policy or beta-corp's doc.
    assert await retriever.delete_document("eu_ai_act_internal_policy", tenant_id="acme") == []
    assert await retriever.delete_document("beta_tenant_confidential", tenant_id="acme") == []

    # Owner can delete own tenant doc; admin can delete any doc.
    deleted_acme = await retriever.delete_document("acme_client_onboarding", tenant_id="acme")
    assert deleted_acme
    assert all(
        d.doc_id != "acme_client_onboarding"
        for d in await retriever.list_documents(tenant_id="acme")
    )
    deleted_global = await retriever.delete_document(
        "eu_ai_act_internal_policy",
        include_all_tenants=True,
    )
    assert deleted_global
