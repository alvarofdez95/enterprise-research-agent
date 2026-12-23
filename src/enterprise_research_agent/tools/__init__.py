"""Tool contracts, real SQL/RAG/Web/MCP tools, stubs, and registry factory."""

from enterprise_research_agent.tools.mcp import (
    DEFAULT_ALLOWED_MCP_TOOLS,
    InProcessMCPBackend,
    MCPBackend,
    MCPResearchTool,
)
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.registry import (
    close_tool_registry,
    create_rag_retriever,
    create_rag_tool,
    create_tool_registry,
    create_web_search_tool,
    default_documents_dir,
)
from enterprise_research_agent.tools.sql import SafeSQLTool, create_seeded_sqlite_connection
from enterprise_research_agent.tools.stubs import StubResearchTool, create_stub_tool_registry
from enterprise_research_agent.tools.web_search import (
    BraveWebSearchBackend,
    StubWebSearchBackend,
    TavilyWebSearchBackend,
    WebSearchBackend,
    WebSearchTool,
)

__all__ = [
    "DEFAULT_ALLOWED_MCP_TOOLS",
    "BraveWebSearchBackend",
    "InProcessMCPBackend",
    "MCPBackend",
    "MCPResearchTool",
    "RAGResearchTool",
    "ResearchTool",
    "SafeSQLTool",
    "StubResearchTool",
    "StubWebSearchBackend",
    "TavilyWebSearchBackend",
    "WebSearchBackend",
    "WebSearchTool",
    "close_tool_registry",
    "create_rag_retriever",
    "create_rag_tool",
    "create_seeded_sqlite_connection",
    "create_stub_tool_registry",
    "create_tool_registry",
    "create_web_search_tool",
    "default_documents_dir",
]
