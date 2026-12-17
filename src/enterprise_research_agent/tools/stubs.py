"""Deterministic offline tool stubs so the research graph runs end-to-end without external infra."""

from enterprise_research_agent.schemas.research import Evidence, SourceTrustLevel, ToolName
from enterprise_research_agent.tools.protocol import ResearchTool


class StubResearchTool:
    """Offline deterministic ResearchTool returning realistic fixture evidence."""

    def __init__(
        self,
        *,
        name: ToolName,
        title: str,
        content: str,
        origin_id: str,
        trust_level: SourceTrustLevel,
        url: str | None = None,
    ) -> None:
        self.name = name
        self._title = title
        self._content = content
        self._origin_id = origin_id
        self._trust_level = trust_level
        self._url = url

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        return [
            Evidence(
                evidence_id="E1",
                source_type=self.name,
                title=self._title,
                content=f"{self._content} (query: {query})",
                origin_id=self._origin_id,
                url=self._url,
                trust_level=self._trust_level,
                tenant_id=tenant_id,
                metadata={"mode": "stub"},
            )
        ]


def create_stub_tool_registry() -> dict[ToolName, ResearchTool]:
    """Build a complete 4-tool offline registry for local demos and integration tests."""
    return {
        "sql_query": StubResearchTool(
            name="sql_query",
            title="2025 Regional Sales Summary (SQL Stub)",
            content="North region reached 4.2M EUR (+18% YoY); South reached 3.1M EUR (+9% YoY).",
            origin_id="sql:sales_2025_by_region",
            trust_level="verified_internal",
        ),
        "rag": StubResearchTool(
            name="rag",
            title="Internal Q4 Operations Memo (RAG Stub)",
            content=(
                "Enterprise expansion in industrial accounts and shorter onboarding cycles drove "
                "North region outperformance in H2 2025."
            ),
            origin_id="doc:q4_ops_memo.md#chunk-1",
            trust_level="internal_unverified",
        ),
        "web_search": StubResearchTool(
            name="web_search",
            title="European B2B AI Market Benchmark 2026 (Web Stub)",
            content=(
                "Average European enterprise software growth reached 12% YoY with compliance-ready "
                "automation leading demand."
            ),
            origin_id="https://example.eu/reports/eu-b2b-ai-2026",
            url="https://example.eu/reports/eu-b2b-ai-2026",
            trust_level="external_untrusted",
        ),
        "mcp": StubResearchTool(
            name="mcp",
            title="CRM Key Accounts Snapshot (MCP Stub)",
            content="Top 10 enterprise accounts renewed at 96% NRR with 3 open compliance reviews.",
            origin_id="mcp:crm:key_accounts_snapshot",
            trust_level="verified_internal",
        ),
    }
