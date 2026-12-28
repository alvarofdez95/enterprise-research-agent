"""Unit tests for WebSearch backends (Stub, Brave, Tavily) and tool registry factory."""

import json

import httpx
import pytest
from pydantic import SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.tools import (
    BraveWebSearchBackend,
    ConfluenceResearchTool,
    MCPResearchTool,
    RAGResearchTool,
    SafeSQLTool,
    StubWebSearchBackend,
    TavilyWebSearchBackend,
    WebSearchBackend,
    WebSearchTool,
    create_tool_registry,
    create_web_search_tool,
)


async def test_stub_web_search_backend_matches_domain_topics_and_fallback() -> None:
    backend = StubWebSearchBackend()
    assert isinstance(backend, WebSearchBackend)

    eu_hits = await backend.search("EU AI Act AESIA guidelines", max_results=3)
    assert len(eu_hits) == 1
    assert "AESIA" in eu_hits[0].title
    assert eu_hits[0].trust_level == "external_untrusted"
    assert eu_hits[0].url is not None and eu_hits[0].url.startswith("https://")

    fallback_hits = await backend.search("obscure topic with no keywords", max_results=2)
    assert len(fallback_hits) == 1
    assert fallback_hits[0].source_type == "web_search"


async def test_brave_backend_sends_token_header_and_filters_invalid_urls() -> None:
    seen_headers: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(dict(request.headers))
        return httpx.Response(
            200,
            json={
                "web": {
                    "results": [
                        {
                            "title": "Valid EU Article",
                            "url": "https://example.eu/ai-act",
                            "description": "Summary of EU AI Act controls.",
                        },
                        {
                            "title": "Bad Scheme Entry",
                            "url": "javascript:alert(1)",
                            "description": "Should be ignored.",
                        },
                    ]
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        backend = BraveWebSearchBackend(api_key="brave-test-token", http_client=client)
        tool = WebSearchTool(backend=backend, max_results=5)
        items = await tool.run("EU AI Act", tenant_id="acme")

    assert seen_headers.get("x-subscription-token") == "brave-test-token"
    assert len(items) == 1
    assert items[0].url == "https://example.eu/ai-act"
    assert items[0].trust_level == "external_untrusted"
    assert items[0].tenant_id == "acme"


async def test_tavily_backend_posts_json_and_normalizes_results() -> None:
    seen_payload: dict[str, object] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_payload.update(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "OWASP Agentic Top 10",
                        "url": "https://owasp.org/agentic",
                        "content": "Guidance on indirect prompt injection and MCP tool poisoning.",
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        backend = TavilyWebSearchBackend(api_key="tavily-test-token", http_client=client)
        items = await backend.search("OWASP MCP security", max_results=3)

    assert seen_payload["api_key"] == "tavily-test-token"
    assert seen_payload["max_results"] == 3
    assert len(items) == 1
    assert items[0].origin_id == "https://owasp.org/agentic"
    assert items[0].trust_level == "external_untrusted"


def test_tool_registry_factory_builds_configured_backends() -> None:
    default_registry = create_tool_registry(Settings())
    assert isinstance(default_registry["sql_query"], SafeSQLTool)
    assert isinstance(default_registry["rag"], RAGResearchTool)
    assert isinstance(default_registry["web_search"], WebSearchTool)
    assert isinstance(default_registry["mcp"], MCPResearchTool)
    assert isinstance(default_registry["confluence"], ConfluenceResearchTool)
    assert set(default_registry) == {"sql_query", "rag", "web_search", "mcp", "confluence"}

    brave_tool = create_web_search_tool(
        Settings(
            web_search_provider="brave",
            brave_search_api_key=SecretStr("brave-secret"),
        )
    )
    assert isinstance(brave_tool.backend, BraveWebSearchBackend)

    tavily_tool = create_web_search_tool(
        Settings(
            web_search_provider="tavily",
            tavily_api_key=SecretStr("tavily-secret"),
        )
    )
    assert isinstance(tavily_tool.backend, TavilyWebSearchBackend)

    pg_registry = create_tool_registry(
        Settings(
            retriever_backend="pgvector",
            database_url=SecretStr("postgresql://u:p@localhost:5432/db"),
        )
    )
    assert isinstance(pg_registry["rag"], RAGResearchTool)

    with pytest.raises(ValueError):
        BraveWebSearchBackend(api_key="   ")

    with pytest.raises(ValueError):
        TavilyWebSearchBackend(api_key="")
