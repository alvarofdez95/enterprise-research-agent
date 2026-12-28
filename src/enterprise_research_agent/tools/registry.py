"""Factory assembling the configured ResearchTool registry from Settings."""

from collections.abc import Mapping
from pathlib import Path

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.rag.embeddings import create_embedding_provider
from enterprise_research_agent.rag.reranker import ChunkReranker, TokenOverlapReranker
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import InMemoryHybridStore, PgVectorStore, VectorStore
from enterprise_research_agent.schemas.research import ToolName
from enterprise_research_agent.tools.mcp import MCPResearchTool
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.sql import SafeSQLTool
from enterprise_research_agent.tools.web_search import (
    BraveWebSearchBackend,
    StubWebSearchBackend,
    TavilyWebSearchBackend,
    WebSearchBackend,
    WebSearchTool,
)


def default_documents_dir() -> Path | None:
    """Locate the default data/documents directory from CWD or repository root."""
    cwd_candidate = Path.cwd() / "data" / "documents"
    if cwd_candidate.is_dir():
        return cwd_candidate
    repo_candidate = Path(__file__).resolve().parents[3] / "data" / "documents"
    if repo_candidate.is_dir():
        return repo_candidate
    return None


def _default_documents_dir() -> Path | None:
    return default_documents_dir()


def create_web_search_tool(settings: Settings) -> WebSearchTool:
    """Build the configured WebSearchTool (stub, brave, or tavily)."""
    backend: WebSearchBackend
    if settings.web_search_provider == "stub":
        backend = StubWebSearchBackend()
    elif settings.web_search_provider == "brave":
        if settings.brave_search_api_key is None:
            raise ValueError("BRAVE_SEARCH_API_KEY is required for brave search.")
        backend = BraveWebSearchBackend(api_key=settings.brave_search_api_key.get_secret_value())
    elif settings.web_search_provider == "tavily":
        if settings.tavily_api_key is None:
            raise ValueError("TAVILY_API_KEY is required for tavily search.")
        backend = TavilyWebSearchBackend(api_key=settings.tavily_api_key.get_secret_value())
    else:
        raise ValueError(f"Unsupported web_search_provider: {settings.web_search_provider!r}")

    return WebSearchTool(backend=backend, max_results=settings.web_search_results)


def create_rag_retriever(settings: Settings) -> RAGRetriever:
    """Build the configured RAGRetriever (embeddings provider, RRF store, optional reranker)."""
    embeddings = create_embedding_provider(settings)
    store: VectorStore

    if settings.retriever_backend == "memory":
        store = InMemoryHybridStore(rrf_k=settings.rag_rrf_k)
    elif settings.retriever_backend == "pgvector":
        if settings.database_url is None:
            raise ValueError("DATABASE_URL is required for pgvector backend.")
        store = PgVectorStore(
            database_url=settings.database_url.get_secret_value(),
            dimensions=embeddings.dimensions,
            rrf_k=settings.rag_rrf_k,
        )
    else:
        raise ValueError(f"Unsupported retriever_backend: {settings.retriever_backend!r}")

    reranker: ChunkReranker | None = TokenOverlapReranker() if settings.rag_rerank_enabled else None
    return RAGRetriever(embeddings=embeddings, store=store, reranker=reranker)


def create_rag_tool(
    settings: Settings,
    *,
    documents_dir: Path | None = None,
) -> RAGResearchTool:
    """Build the configured RAGResearchTool (in-memory hybrid or optional pgvector)."""
    retriever = create_rag_retriever(settings)
    resolved_dir: Path | None = None
    if settings.retriever_backend == "memory":
        resolved_dir = documents_dir if documents_dir is not None else default_documents_dir()

    return RAGResearchTool(
        retriever=retriever,
        top_k=settings.rag_top_k,
        documents_dir=resolved_dir,
    )


def create_tool_registry(
    settings: Settings | None = None,
    *,
    documents_dir: Path | None = None,
    llm: LLMClient | None = None,
) -> dict[ToolName, ResearchTool]:
    """Assemble the complete 4-tool registry (Safe SQL, Hybrid RAG, Web Search, and MCP)."""
    active = settings or get_settings()
    sql_llm = (
        llm
        if llm is not None
        else (create_llm_client(active) if active.llm_provider != "mock" else None)
    )
    return {
        "sql_query": SafeSQLTool(llm=sql_llm),
        "rag": create_rag_tool(active, documents_dir=documents_dir),
        "web_search": create_web_search_tool(active),
        "mcp": MCPResearchTool(),
    }


def close_tool_registry(tools: Mapping[ToolName, ResearchTool]) -> None:
    """Release resources held by any tool in the registry that exposes a close() hook."""
    for tool in tools.values():
        close_fn = getattr(tool, "close", None)
        if callable(close_fn):
            close_fn()
