"""RAG ingestion, hybrid RRF retrieval, reranking, multi-tenant isolation, and GDPR erasure."""

from enterprise_research_agent.rag.embeddings import (
    EmbeddingProvider,
    HashEmbeddings,
    LocalEmbeddings,
    OpenAIEmbeddings,
    create_embedding_provider,
    tokenize,
)
from enterprise_research_agent.rag.ingestion import (
    ALLOWED_DOCUMENT_EXTENSIONS,
    DocumentTooLargeError,
    UnsupportedDocumentTypeError,
    chunk_document,
    extract_pdf_pages,
    extract_pdf_text,
    load_documents_from_dir,
    parse_markdown_document,
    parse_uploaded_document,
    sanitize_doc_id,
)
from enterprise_research_agent.rag.models import (
    Document,
    DocumentChunk,
    DocumentIngestionJob,
    DocumentSummary,
    ErasureRecord,
    IngestionJobStatus,
    ScoredChunk,
)
from enterprise_research_agent.rag.reranker import (
    ChunkReranker,
    CrossEncoderReranker,
    TokenOverlapReranker,
)
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import (
    InMemoryHybridStore,
    PgVectorStore,
    VectorStore,
    reciprocal_rank_fusion,
)

__all__ = [
    "ALLOWED_DOCUMENT_EXTENSIONS",
    "ChunkReranker",
    "CrossEncoderReranker",
    "Document",
    "DocumentChunk",
    "DocumentIngestionJob",
    "DocumentSummary",
    "DocumentTooLargeError",
    "EmbeddingProvider",
    "ErasureRecord",
    "HashEmbeddings",
    "InMemoryHybridStore",
    "IngestionJobStatus",
    "LocalEmbeddings",
    "OpenAIEmbeddings",
    "PgVectorStore",
    "RAGRetriever",
    "ScoredChunk",
    "TokenOverlapReranker",
    "UnsupportedDocumentTypeError",
    "VectorStore",
    "chunk_document",
    "create_embedding_provider",
    "extract_pdf_pages",
    "extract_pdf_text",
    "load_documents_from_dir",
    "parse_markdown_document",
    "parse_uploaded_document",
    "reciprocal_rank_fusion",
    "sanitize_doc_id",
    "tokenize",
]
