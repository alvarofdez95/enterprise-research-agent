"""Structural Protocol defining the contract for all research tool backends."""

from typing import Protocol, runtime_checkable

from enterprise_research_agent.schemas.research import Evidence, ToolName


@runtime_checkable
class ResearchTool(Protocol):
    """Provider-agnostic async interface for retrieval tools invoked by the agent graph."""

    name: ToolName

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        """Execute a tool query and return normalized Evidence records."""
        ...
