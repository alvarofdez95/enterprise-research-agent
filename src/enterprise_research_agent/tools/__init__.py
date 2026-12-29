"""Tool contracts, real SQL/RAG/Web/MCP/Confluence tools, stubs, and extensible registry."""

from enterprise_research_agent.tools.confluence import (
    DEFAULT_ALLOWED_CONFLUENCE_TOOLS,
    ConfluenceBackend,
    ConfluencePage,
    ConfluenceResearchTool,
    HTTPConfluenceBackend,
    StubConfluenceBackend,
)
from enterprise_research_agent.tools.mcp import (
    DEFAULT_ALLOWED_MCP_TOOLS,
    InProcessMCPBackend,
    MCPBackend,
    MCPResearchTool,
    RemoteMCPBackend,
)
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.registry import (
    TOOL_ENTRY_POINT_GROUP,
    ToolFactory,
    close_tool_registry,
    create_confluence_tool,
    create_mcp_tool,
    create_rag_retriever,
    create_rag_tool,
    create_tool_registry,
    create_web_search_tool,
    default_documents_dir,
    list_registered_tool_factories,
    load_entry_point_tool_factories,
    register_tool_factory,
    unregister_tool_factory,
    validate_tool_name,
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
    "DEFAULT_ALLOWED_CONFLUENCE_TOOLS",
    "DEFAULT_ALLOWED_MCP_TOOLS",
    "TOOL_ENTRY_POINT_GROUP",
    "BraveWebSearchBackend",
    "ConfluenceBackend",
    "ConfluencePage",
    "ConfluenceResearchTool",
    "HTTPConfluenceBackend",
    "InProcessMCPBackend",
    "MCPBackend",
    "MCPResearchTool",
    "RAGResearchTool",
    "RemoteMCPBackend",
    "ResearchTool",
    "SafeSQLTool",
    "StubConfluenceBackend",
    "StubResearchTool",
    "StubWebSearchBackend",
    "TavilyWebSearchBackend",
    "ToolFactory",
    "WebSearchBackend",
    "WebSearchTool",
    "close_tool_registry",
    "create_confluence_tool",
    "create_mcp_tool",
    "create_rag_retriever",
    "create_rag_tool",
    "create_seeded_sqlite_connection",
    "create_stub_tool_registry",
    "create_tool_registry",
    "create_web_search_tool",
    "default_documents_dir",
    "list_registered_tool_factories",
    "load_entry_point_tool_factories",
    "register_tool_factory",
    "unregister_tool_factory",
    "validate_tool_name",
]
