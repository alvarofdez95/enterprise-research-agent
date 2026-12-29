"""Extensible factory and entry-point registry assembling ResearchTool instances from Settings."""

import importlib
import importlib.metadata
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.rag.embeddings import create_embedding_provider
from enterprise_research_agent.rag.reranker import ChunkReranker, TokenOverlapReranker
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import InMemoryHybridStore, PgVectorStore, VectorStore
from enterprise_research_agent.schemas.research import TOOL_NAME_PATTERN, ToolName
from enterprise_research_agent.tools.confluence import (
    ConfluenceBackend,
    ConfluenceResearchTool,
    HTTPConfluenceBackend,
    StubConfluenceBackend,
)
from enterprise_research_agent.tools.mcp import (
    InProcessMCPBackend,
    MCPBackend,
    MCPResearchTool,
    RemoteMCPBackend,
)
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

TOOL_ENTRY_POINT_GROUP = "enterprise_research_agent.tools"
ToolFactory = Callable[[Settings], ResearchTool]

_TOOL_NAME_RE = re.compile(TOOL_NAME_PATTERN)
_REGISTERED_TOOL_FACTORIES: dict[str, ToolFactory] = {}


def validate_tool_name(name: str) -> str:
    """Validate that a tool identifier conforms to ToolName syntax."""
    cleaned = name.strip()
    if not _TOOL_NAME_RE.match(cleaned):
        raise ValueError(f"Invalid tool name {name!r}: must match pattern {TOOL_NAME_PATTERN}.")
    return cleaned


def register_tool_factory(name: str, factory: ToolFactory) -> None:
    """Register a custom ResearchTool factory programmatically by ToolName."""
    validated = validate_tool_name(name)
    _REGISTERED_TOOL_FACTORIES[validated] = factory


def unregister_tool_factory(name: str) -> None:
    """Remove a previously registered custom ResearchTool factory."""
    _REGISTERED_TOOL_FACTORIES.pop(name, None)


def list_registered_tool_factories() -> dict[str, ToolFactory]:
    """Return a shallow copy of programmatically registered custom tool factories."""
    return dict(_REGISTERED_TOOL_FACTORIES)


def load_entry_point_tool_factories(
    *,
    group: str = TOOL_ENTRY_POINT_GROUP,
) -> dict[str, ToolFactory]:
    """Discover third-party ResearchTool factories registered via Python entry points."""
    discovered: dict[str, ToolFactory] = {}
    eps = importlib.metadata.entry_points().select(group=group)
    for ep in eps:
        tool_name = validate_tool_name(ep.name)
        loaded = ep.load()
        if not callable(loaded):
            raise TypeError(
                f"Entry point '{ep.name}' in group '{group}' must resolve to a callable factory."
            )
        discovered[tool_name] = loaded
    return discovered


def _load_configured_factory(spec: str) -> tuple[str | None, ToolFactory]:
    """Load a configured factory spec ('module:attr' or 'tool_name=module:attr')."""
    explicit_name: str | None = None
    target = spec.strip()
    if "=" in target:
        raw_name, target = target.split("=", 1)
        explicit_name = validate_tool_name(raw_name)
    if ":" not in target:
        raise ValueError(
            f"Invalid EXTRA_TOOL_FACTORIES entry {spec!r}: expected 'module.path:factory'."
        )
    module_name, attr_name = target.split(":", 1)
    module = importlib.import_module(module_name.strip())
    factory = getattr(module, attr_name.strip(), None)
    if not callable(factory):
        raise ValueError(f"Configured tool factory {spec!r} did not resolve to a callable.")
    return explicit_name, factory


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


def create_mcp_tool(settings: Settings) -> MCPResearchTool:
    """Build the policy-governed MCPResearchTool (in-process or remote StreamableHTTP)."""
    backend: MCPBackend
    if settings.mcp_server_url is not None:
        backend = RemoteMCPBackend(
            settings.mcp_server_url,
            timeout_seconds=settings.tool_timeout_seconds,
        )
    else:
        backend = InProcessMCPBackend()
    return MCPResearchTool(backend=backend)


def create_confluence_tool(settings: Settings) -> ConfluenceResearchTool:
    """Build the policy-governed ConfluenceResearchTool (offline stub or live REST API)."""
    backend: ConfluenceBackend
    if settings.confluence_base_url and settings.confluence_api_token is not None:
        backend = HTTPConfluenceBackend(
            base_url=settings.confluence_base_url,
            api_token=settings.confluence_api_token.get_secret_value(),
            timeout_seconds=settings.tool_timeout_seconds,
        )
    else:
        backend = StubConfluenceBackend()
    return ConfluenceResearchTool(
        backend=backend,
        max_results=settings.confluence_max_results,
    )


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
    """Assemble built-in tools plus entry-point, configured, and registered plugin tools."""
    active = settings or get_settings()
    sql_llm = (
        llm
        if llm is not None
        else (create_llm_client(active) if active.llm_provider != "mock" else None)
    )
    registry: dict[ToolName, ResearchTool] = {
        "sql_query": SafeSQLTool(llm=sql_llm),
        "rag": create_rag_tool(active, documents_dir=documents_dir),
        "web_search": create_web_search_tool(active),
        "mcp": create_mcp_tool(active),
    }
    if active.confluence_enabled:
        registry["confluence"] = create_confluence_tool(active)

    # 1. Python entry-point plugins (enterprise_research_agent.tools)
    for ep_name, ep_factory in load_entry_point_tool_factories().items():
        tool = ep_factory(active)
        tool_key = validate_tool_name(getattr(tool, "name", ep_name))
        registry[tool_key] = tool

    # 2. Configured EXTRA_TOOL_FACTORIES ('module:factory' or 'name=module:factory')
    for spec in active.extra_tool_factories:
        explicit_name, factory = _load_configured_factory(spec)
        tool = factory(active)
        tool_key = validate_tool_name(explicit_name or getattr(tool, "name", ""))
        registry[tool_key] = tool

    # 3. Programmatically registered factories (register_tool_factory)
    for reg_name, reg_factory in _REGISTERED_TOOL_FACTORIES.items():
        tool = reg_factory(active)
        tool_key = validate_tool_name(getattr(tool, "name", reg_name))
        registry[tool_key] = tool

    return registry


def close_tool_registry(tools: Mapping[ToolName, ResearchTool]) -> None:
    """Release resources held by any tool in the registry that exposes a close() hook."""
    for tool in tools.values():
        close_fn = getattr(tool, "close", None)
        if callable(close_fn):
            close_fn()
