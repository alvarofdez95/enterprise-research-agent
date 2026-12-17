"""Web search backends (Stub, Brave, Tavily) and ResearchTool adapter."""

from typing import Any, Protocol, runtime_checkable

import httpx

from enterprise_research_agent.schemas.research import Evidence, ToolName


@runtime_checkable
class WebSearchBackend(Protocol):
    """Provider-agnostic async web search contract."""

    provider: str

    async def search(self, query: str, *, max_results: int = 5) -> list[Evidence]:
        """Execute a web query and return normalized untrusted Evidence items."""
        ...


class StubWebSearchBackend:
    """Deterministic offline web search fixture backend for tests and local demos."""

    provider = "stub"

    _FIXTURES: tuple[tuple[tuple[str, ...], str, str, str], ...] = (
        (
            ("ai act", "aesia", "gdpr", "rgpd", "normativa", "compliance", "regulation"),
            "EU AI Act & AESIA Technical Guidelines 2026",
            (
                "EU AI Act Art. 50 transparency obligations apply from August 2026, while AESIA "
                "Guides 10 and 11 detail technical robustness and cybersecurity evidence."
            ),
            "https://digital-strategy.ec.europa.eu/en/policies/regulatory-framework-ai",
        ),
        (
            ("market", "mercado", "trend", "tendencia", "sales", "ventas", "europe", "europa"),
            "European B2B AI Market Benchmark 2026",
            (
                "European enterprise software grew 12% YoY in 2025-2026, led by vertical agentic "
                "automation and compliance-verified RAG deployments."
            ),
            "https://example.eu/reports/eu-b2b-ai-benchmark-2026",
        ),
        (
            ("mcp", "security", "seguridad", "injection", "owasp", "red team"),
            "OWASP Top 10 for Agentic Applications & MCP Security",
            (
                "Indirect prompt injection, MCP tool poisoning, and excessive agency are the "
                "leading risks audited in enterprise LLM agent deployments."
            ),
            "https://owasp.org/www-project-top-10-for-large-language-model-applications/",
        ),
    )

    async def search(self, query: str, *, max_results: int = 5) -> list[Evidence]:
        normalized = query.lower()
        matched: list[Evidence] = []

        for keywords, title, snippet, url in self._FIXTURES:
            if any(word in normalized for word in keywords):
                matched.append(
                    Evidence(
                        evidence_id=f"E{len(matched) + 1}",
                        source_type="web_search",
                        title=title,
                        content=snippet,
                        origin_id=url,
                        url=url,
                        trust_level="external_untrusted",
                        metadata={"provider": self.provider},
                    )
                )

        if not matched:
            _, title, snippet, url = self._FIXTURES[1]
            matched.append(
                Evidence(
                    evidence_id="E1",
                    source_type="web_search",
                    title=title,
                    content=f"{snippet} (query: {query})",
                    origin_id=url,
                    url=url,
                    trust_level="external_untrusted",
                    metadata={"provider": self.provider},
                )
            )

        return matched[:max_results]


class BraveWebSearchBackend:
    """Async web search adapter for the Brave Search REST API."""

    provider = "brave"
    endpoint = "https://api.search.brave.com/res/v1/web/search"

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("BraveWebSearchBackend requires a non-empty api_key.")
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._http_client = http_client

    async def search(self, query: str, *, max_results: int = 5) -> list[Evidence]:
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": self._api_key,
        }
        params: dict[str, str | int] = {"q": query, "count": max_results}

        if self._http_client is not None:
            response = await self._http_client.get(self.endpoint, headers=headers, params=params)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(self.endpoint, headers=headers, params=params)

        response.raise_for_status()
        payload: dict[str, Any] = response.json()
        raw_results = payload.get("web", {}).get("results", [])

        evidence: list[Evidence] = []
        for item in raw_results[:max_results]:
            url = str(item.get("url", "")).strip()
            title = str(item.get("title", "")).strip()
            description = str(item.get("description", "")).strip()
            if not url.startswith(("http://", "https://")) or not title or not description:
                continue
            evidence.append(
                Evidence(
                    evidence_id=f"E{len(evidence) + 1}",
                    source_type="web_search",
                    title=title,
                    content=description,
                    origin_id=url,
                    url=url,
                    trust_level="external_untrusted",
                    metadata={"provider": self.provider},
                )
            )
        return evidence


class TavilyWebSearchBackend:
    """Async web search adapter for the Tavily Search REST API."""

    provider = "tavily"
    endpoint = "https://api.tavily.com/search"

    def __init__(
        self,
        *,
        api_key: str,
        timeout_seconds: float = 10.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("TavilyWebSearchBackend requires a non-empty api_key.")
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._http_client = http_client

    async def search(self, query: str, *, max_results: int = 5) -> list[Evidence]:
        body = {
            "api_key": self._api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
        }

        if self._http_client is not None:
            response = await self._http_client.post(self.endpoint, json=body)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.post(self.endpoint, json=body)

        response.raise_for_status()
        payload: dict[str, Any] = response.json()
        raw_results = payload.get("results", [])

        evidence: list[Evidence] = []
        for item in raw_results[:max_results]:
            url = str(item.get("url", "")).strip()
            title = str(item.get("title", "")).strip()
            content = str(item.get("content", "")).strip()
            if not url.startswith(("http://", "https://")) or not title or not content:
                continue
            evidence.append(
                Evidence(
                    evidence_id=f"E{len(evidence) + 1}",
                    source_type="web_search",
                    title=title,
                    content=content,
                    origin_id=url,
                    url=url,
                    trust_level="external_untrusted",
                    metadata={"provider": self.provider},
                )
            )
        return evidence


class WebSearchTool:
    """ResearchTool adapter enforcing external_untrusted tagging on all web results."""

    name: ToolName = "web_search"

    def __init__(
        self,
        *,
        backend: WebSearchBackend | None = None,
        max_results: int = 5,
    ) -> None:
        self.backend: WebSearchBackend = backend or StubWebSearchBackend()
        self._max_results = max_results

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        items = await self.backend.search(query, max_results=self._max_results)
        return [
            item.model_copy(
                update={
                    "trust_level": "external_untrusted",
                    "tenant_id": tenant_id,
                }
            )
            for item in items
        ]
