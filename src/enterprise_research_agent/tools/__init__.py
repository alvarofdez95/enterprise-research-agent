"""Tool contracts and deterministic offline stubs for multi-source research."""

from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.stubs import StubResearchTool, create_stub_tool_registry

__all__ = ["ResearchTool", "StubResearchTool", "create_stub_tool_registry"]
