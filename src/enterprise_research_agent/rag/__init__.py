"""RAG ingestion, hybrid retrieval, multi-tenant isolation, and GDPR erasure."""

from enterprise_research_agent.rag.embeddings import (
    EmbeddingProvider,
    HashEmbeddings,
    OpenAIEmbeddings,
    tokenize,
)
from enterprise_research_agent.rag.ingestion import (
    ALLOWED_DOCUMENT_EXTENSIONS,
    DocumentTooLargeError,
    UnsupportedDocumentTypeError,
    chunk_document,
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
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import (
    InMemoryHybridStore,
    PgVectorStore,
    VectorStore,
)

__all__ = [
    "ALLOWED_DOCUMENT_EXTENSIONS",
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
    "OpenAIEmbeddings",
    "PgVectorStore",
    "RAGRetriever",
    "ScoredChunk",
    "UnsupportedDocumentTypeError",
    "VectorStore",
    "chunk_document",
    "extract_pdf_text",
    "load_documents_from_dir",
    "parse_markdown_document",
    "parse_uploaded_document",
    "sanitize_doc_id",
    "tokenize",
]
