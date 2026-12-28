"""High-level RAG retriever coordinating ingestion, embedding, search, and GDPR erasure."""

from collections.abc import Sequence
from pathlib import Path

from enterprise_research_agent.rag.embeddings import EmbeddingProvider, HashEmbeddings
from enterprise_research_agent.rag.ingestion import chunk_document, load_documents_from_dir
from enterprise_research_agent.rag.models import (
    Document,
    DocumentChunk,
    DocumentSummary,
    ErasureRecord,
    ScoredChunk,
)
from enterprise_research_agent.rag.reranker import ChunkReranker
from enterprise_research_agent.rag.store import InMemoryHybridStore, VectorStore


class RAGRetriever:
    """Facade combining an EmbeddingProvider, RRF VectorStore, and optional ChunkReranker."""

    def __init__(
        self,
        *,
        embeddings: EmbeddingProvider | None = None,
        store: VectorStore | None = None,
        reranker: ChunkReranker | None = None,
        chunk_size: int = 600,
        chunk_overlap: int = 100,
        rerank_candidate_multiplier: int = 3,
    ) -> None:
        self.embeddings: EmbeddingProvider = embeddings or HashEmbeddings()
        self.store: VectorStore = store or InMemoryHybridStore()
        self.reranker: ChunkReranker | None = reranker
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._rerank_candidate_multiplier = max(1, rerank_candidate_multiplier)

    async def ingest_documents(self, documents: Sequence[Document]) -> int:
        """Chunk, embed, and upsert documents into the underlying vector store."""
        chunks: list[DocumentChunk] = []
        for doc in documents:
            chunks.extend(
                chunk_document(
                    doc,
                    chunk_size=self._chunk_size,
                    chunk_overlap=self._chunk_overlap,
                )
            )
        if not chunks:
            return 0

        vectors = await self.embeddings.embed_texts(
            [
                (
                    f"{chunk.title}\n{chunk.section}\n{chunk.content}"
                    if chunk.section
                    else f"{chunk.title}\n{chunk.content}"
                )
                for chunk in chunks
            ]
        )
        return await self.store.upsert(chunks, vectors)

    def ensure_store_schema(self) -> None:
        """Initialize the underlying store schema when supported (e.g. PgVectorStore)."""
        ensure_fn = getattr(self.store, "ensure_schema", None)
        if callable(ensure_fn):
            ensure_fn()

    async def count_chunks(self) -> int:
        """Return total chunks currently indexed in the underlying vector store."""
        return await self.store.count_chunks()

    async def reset(self) -> int:
        """Clear all indexed chunks from the underlying vector store."""
        return await self.store.clear()

    async def ingest_directory(self, directory: Path, *, reset: bool = False) -> int:
        """Load and index all supported documents inside a folder."""
        if reset:
            await self.reset()
        docs = load_documents_from_dir(directory)
        return await self.ingest_documents(docs)

    async def retrieve(
        self,
        query: str,
        *,
        top_k: int = 5,
        tenant_id: str | None = None,
    ) -> list[ScoredChunk]:
        """Embed the query, fetch RRF-ranked tenant-visible chunks, and optionally rerank."""
        vectors = await self.embeddings.embed_texts([query])
        if self.reranker is None:
            return await self.store.search(query, vectors[0], top_k=top_k, tenant_id=tenant_id)

        candidate_k = max(top_k * self._rerank_candidate_multiplier, top_k + 5)
        candidates = await self.store.search(
            query,
            vectors[0],
            top_k=candidate_k,
            tenant_id=tenant_id,
        )
        return await self.reranker.rerank(query, candidates, top_k=top_k)

    async def erase_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> ErasureRecord:
        """Execute verifiable GDPR Art. 17 deletion across the store."""
        return await self.store.erase_by_data_subject(data_subject_id, tenant_id=tenant_id)

    async def list_documents(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        data_subject_id: str | None = None,
    ) -> list[DocumentSummary]:
        """List distinct indexed documents visible to the authorized tenant."""
        return await self.store.list_documents(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
            data_subject_id=data_subject_id,
        )

    async def delete_document(
        self,
        doc_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> list[str]:
        """Delete a single indexed document scoped to the authorized tenant."""
        return await self.store.delete_document(
            doc_id,
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
