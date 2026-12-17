"""RAG ingestion, hybrid retrieval, multi-tenant isolation, and GDPR erasure."""

from enterprise_research_agent.rag.embeddings import (
    EmbeddingProvider,
    HashEmbeddings,
    OpenAIEmbeddings,
    tokenize,
)
from enterprise_research_agent.rag.ingestion import (
    chunk_document,
    load_documents_from_dir,
    parse_markdown_document,
)
from enterprise_research_agent.rag.models import (
    Document,
    DocumentChunk,
    ErasureRecord,
    ScoredChunk,
)
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import (
    InMemoryHybridStore,
    PgVectorStore,
    VectorStore,
)

__all__ = [
    "Document",
    "DocumentChunk",
    "EmbeddingProvider",
    "ErasureRecord",
    "HashEmbeddings",
    "InMemoryHybridStore",
    "OpenAIEmbeddings",
    "PgVectorStore",
    "RAGRetriever",
    "ScoredChunk",
    "VectorStore",
    "chunk_document",
    "load_documents_from_dir",
    "parse_markdown_document",
    "tokenize",
]
