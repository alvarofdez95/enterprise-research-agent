"""Tool contracts, real RAG/Web Search tools, offline stubs, and tool registry factory."""

from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.registry import (
    create_rag_tool,
    create_tool_registry,
    create_web_search_tool,
)
from enterprise_research_agent.tools.stubs import StubResearchTool, create_stub_tool_registry
from enterprise_research_agent.tools.web_search import (
    BraveWebSearchBackend,
    StubWebSearchBackend,
    TavilyWebSearchBackend,
    WebSearchBackend,
    WebSearchTool,
)

__all__ = [
    "BraveWebSearchBackend",
    "RAGResearchTool",
    "ResearchTool",
    "StubResearchTool",
    "StubWebSearchBackend",
    "TavilyWebSearchBackend",
    "WebSearchBackend",
    "WebSearchTool",
    "create_rag_tool",
    "create_stub_tool_registry",
    "create_tool_registry",
    "create_web_search_tool",
]
