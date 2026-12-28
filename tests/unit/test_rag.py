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
    assert results[0].vector_score == 0.92
    assert results[0].score > 0.0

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


def test_chunk_document_splits_by_markdown_headings_and_tracks_pages() -> None:
    md_doc = Document(
        doc_id="handbook",
        title="Security Handbook",
        content=(
            "# Security Policy\n\n"
            "Overview of security principles.\n\n"
            "## Access Control\n\n"
            "All API routes require Bearer authentication.\n\n"
            "### Token Rotation\n\n"
            "Rotate API keys every 90 days.\n\n"
            "## Incident Response\n\n"
            "```markdown\n"
            "# Not a real heading inside code fence\n"
            "```\n\n"
            "Escalate critical incidents within 1 hour.\n"
        ),
        tenant_id="acme",
        trust_level="verified_internal",
    )

    chunks = chunk_document(md_doc, chunk_size=500, chunk_overlap=50)
    sections = [chunk.section for chunk in chunks]
    assert sections == [
        "Security Policy",
        "Security Policy > Access Control",
        "Security Policy > Access Control > Token Rotation",
        "Security Policy > Incident Response",
    ]
    assert all(chunk.metadata.get("section") == chunk.section for chunk in chunks)
    assert all(chunk.page is None for chunk in chunks)

    # Multi-page PDF / form-feed documents track 1-indexed page numbers.
    paged_doc = Document(
        doc_id="annual_pdf",
        title="Annual Compliance Report",
        content="Page one summary on GDPR controls.\fPage two findings on EU AI Act Art. 50.",
        tenant_id="acme",
        metadata={"file_type": "pdf", "source_file": "annual.pdf"},
    )
    paged_chunks = chunk_document(paged_doc, chunk_size=500, chunk_overlap=50)
    assert [c.page for c in paged_chunks] == [1, 2]
    assert [c.metadata.get("page") for c in paged_chunks] == [1, 2]


def test_extract_pdf_pages_handles_multipage_streams() -> None:
    import zlib

    from enterprise_research_agent.rag import extract_pdf_pages, parse_uploaded_document

    p1 = zlib.compress(b"BT /F1 12 Tf (First page telemetry) Tj ET")
    p2 = zlib.compress(b"BT /F1 12 Tf (Second page compliance) Tj ET")
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + p1 + b"\nendstream\nendobj\n"
        b"2 0 obj\n<< /Filter /FlateDecode >>\nstream\n" + p2 + b"\nendstream\nendobj\n%%EOF\n"
    )

    pages = extract_pdf_pages(pdf_bytes)
    assert pages == ["First page telemetry", "Second page compliance"]

    doc = parse_uploaded_document(
        filename="two_pages.pdf",
        raw_bytes=pdf_bytes,
        tenant_id="acme",
        content_type="application/pdf",
    )
    assert doc.metadata["page_count"] == 2
    chunks = chunk_document(doc)
    assert [c.page for c in chunks] == [1, 2]


def test_reciprocal_rank_fusion_combines_dense_and_lexical_ranks() -> None:
    from enterprise_research_agent.rag import reciprocal_rank_fusion

    c1 = DocumentChunk(
        chunk_id="c1",
        doc_id="d1",
        title="Doc 1",
        content="Strong dense + strong lexical match",
        chunk_index=0,
    )
    c2 = DocumentChunk(
        chunk_id="c2",
        doc_id="d2",
        title="Doc 2",
        content="Strong dense only",
        chunk_index=0,
    )
    c3 = DocumentChunk(
        chunk_id="c3",
        doc_id="d3",
        title="Doc 3",
        content="Strong lexical only",
        chunk_index=0,
    )

    fused = reciprocal_rank_fusion(
        [c1, c2, c3],
        vector_scores={"c1": 0.80, "c2": 0.99, "c3": 0.0},
        lexical_scores={"c1": 0.85, "c2": 0.0, "c3": 0.95},
        rrf_k=60,
    )
    # c1 ranks #2 in both modalities (2/62), beating single-modality rank #1 (1/61).
    assert fused[0].chunk.chunk_id == "c1"
    assert fused[0].score == round(1 / 62 + 1 / 62, 6)
    assert fused[1].score == round(1 / 61, 6)


async def test_optional_rerankers_and_section_page_citation_rendering(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from enterprise_research_agent.rag import (
        CrossEncoderReranker,
        LocalEmbeddings,
        TokenOverlapReranker,
        create_embedding_provider,
    )
    from enterprise_research_agent.schemas.research import Citation, ResearchReport
    from enterprise_research_agent.tools.registry import create_rag_retriever

    # 1. LocalEmbeddings adapter with injected model + missing dependency error.
    class _FakeSentenceModel:
        def get_sentence_embedding_dimension(self) -> int:
            return 32

        def encode(
            self, texts: list[str], *, normalize_embeddings: bool = True
        ) -> list[list[float]]:
            del normalize_embeddings
            return [[0.25] * 32 for _ in texts]

    local_emb = LocalEmbeddings(model_instance=_FakeSentenceModel())
    assert local_emb.dimensions == 32
    assert len(await local_emb.embed_texts(["alpha", "beta"])) == 2
    assert await local_emb.embed_texts([]) == []

    # 2. CrossEncoderReranker with injected model reorders by predicted score.
    class _FakeCrossEncoder:
        def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
            return [0.1 if "generic" in text else 0.95 for _, text in pairs]

    cross_reranker = CrossEncoderReranker(model_instance=_FakeCrossEncoder())
    doc_a = Document(
        doc_id="doc_generic",
        title="General Notes",
        content="## Notes\n\nGeneric discussion about enterprise operations.",
        tenant_id="acme",
    )
    doc_b = Document(
        doc_id="doc_specific",
        title="SLA Policy",
        content=(
            "## Retention SLA\n\n"
            "Exact retention SLA window is 90 days for ACME telemetry.\fPage 2 appendix."
        ),
        tenant_id="acme",
        metadata={"file_type": "pdf", "source_file": "sla.pdf"},
    )
    retriever = RAGRetriever(reranker=TokenOverlapReranker())
    await retriever.ingest_documents([doc_a, doc_b])

    hits = await retriever.retrieve("exact retention SLA window 90 days", top_k=2, tenant_id="acme")
    assert hits[0].chunk.doc_id == "doc_specific"
    assert hits[0].rerank_score is not None
    assert hits[0].chunk.section == "Retention SLA"
    assert hits[0].chunk.page == 1

    cross_hits = await cross_reranker.rerank("retention SLA", hits, top_k=2)
    assert cross_hits[0].chunk.doc_id == "doc_specific"
    assert cross_hits[0].rerank_score == 0.95

    # 3. RAGResearchTool propagates section/page metadata and ResearchReport formats it in Sources.
    tool = RAGResearchTool(retriever=retriever, top_k=2)
    evidence = await tool.run("exact retention SLA window 90 days", tenant_id="acme")
    assert evidence[0].metadata["section"] == "Retention SLA"
    assert evidence[0].metadata["page"] == 1
    assert evidence[0].metadata["fusion_method"] == "rrf"

    report = ResearchReport(
        query="What is the retention SLA?",
        executive_summary="Retention SLA is 90 days [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Retention SLA is 90 days.")],
        analysis="Confirmed in [E1].",
        cited_evidence_ids=["E1"],
    )
    md = report.to_markdown(evidence_map={ev.evidence_id: ev for ev in evidence})
    assert "section: Retention SLA, p. 1" in md

    # 4. Settings + factory wiring for hash, openai, local, and reranker toggle.
    hash_settings = Settings(embeddings_provider="hash", rag_rrf_k=50, rag_rerank_enabled=True)
    built_retriever = create_rag_retriever(hash_settings)
    assert isinstance(built_retriever.embeddings, HashEmbeddings)
    assert isinstance(built_retriever.reranker, TokenOverlapReranker)
    assert hash_settings.public_summary()["embeddings_provider"] == "hash"
    assert hash_settings.public_summary()["rag_rerank_enabled"] is True

    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        Settings(embeddings_provider="openai", openai_api_key=None)

    real_import = builtins.__import__

    def _block_st(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "sentence_transformers":
            raise ImportError("missing sentence_transformers")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _block_st)
    with pytest.raises(LLMProviderDependencyError, match="sentence-transformers"):
        create_embedding_provider(Settings(embeddings_provider="local"))
    with pytest.raises(LLMProviderDependencyError, match="sentence-transformers"):
        CrossEncoderReranker()
