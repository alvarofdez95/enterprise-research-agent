"""Policy-governed Confluence wiki connector with offline stub and live REST API backends."""

import re
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, Field

from enterprise_research_agent.schemas.research import Evidence, SourceTrustLevel, ToolName
from enterprise_research_agent.security.mcp_policy import (
    MCPPolicyViolation,
    MCPToolDescriptor,
    ToolPolicy,
)

DEFAULT_ALLOWED_CONFLUENCE_TOOLS: frozenset[str] = frozenset({"search_confluence_pages"})
_TOKEN_RE = re.compile(r"[a-z0-9áéíóúüñ]+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


class ConfluencePage(BaseModel):
    """Normalized Confluence wiki page returned by a stub or live REST backend."""

    page_id: str = Field(min_length=1)
    space: str = Field(min_length=1)
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    url: str = Field(min_length=1)
    updated_at: str = "2026-01-15"
    tenant_id: str | None = None
    trust_level: SourceTrustLevel = "verified_internal"


@runtime_checkable
class ConfluenceBackend(Protocol):
    """Async backend contract exposing Confluence operations as policy-checked descriptors."""

    async def list_tools(self) -> list[MCPToolDescriptor]:
        """Return tool descriptors exposed by this Confluence connector."""
        ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> list[ConfluencePage]:
        """Execute a named read-only Confluence tool operation."""
        ...


_STUB_CONFLUENCE_PAGES: tuple[ConfluencePage, ...] = (
    ConfluencePage(
        page_id="ADR-014",
        space="ENG",
        title="ADR-014: EU Sovereign Deployment & pgvector Residency Architecture",
        content=(
            "Architecture Decision Record ADR-014 mandates deploying regulated PostgreSQL + "
            "pgvector clusters in eu-central-1 (Frankfurt) or eu-south-2 (Madrid) with "
            "per-tenant HNSW reindexing after GDPR Art. 17 erasure requests. Fallback routing "
            "must preserve strict tenant isolation across all connectors."
        ),
        url="https://wiki.internal.example/spaces/ENG/pages/ADR-014",
        updated_at="2026-02-10",
        tenant_id=None,
        trust_level="verified_internal",
    ),
    ConfluencePage(
        page_id="RUNBOOK-042",
        space="SEC",
        title="Incident Response Runbook: Prompt Injection & Tool Poisoning Containment",
        content=(
            "Standard Operating Playbook RUNBOOK-042 defines containment steps for indirect "
            "prompt injection and Shadow MCP tool poisoning: isolate the offending connector "
            "in ToolPolicy, rotate tenant API keys within 60 minutes, preserve immutable Art. 12 "
            "audit logs for 90 days, and notify the DPO."
        ),
        url="https://wiki.internal.example/spaces/SEC/pages/RUNBOOK-042",
        updated_at="2026-03-04",
        tenant_id=None,
        trust_level="verified_internal",
    ),
    ConfluencePage(
        page_id="ACME-WIKI-07",
        space="ACME",
        title="ACME Industrial Deployment Playbook & ERP Sync Runbook",
        content=(
            "ACME Industrial wiki playbook for plant telemetry integration: read-only SQL "
            "connectors synchronize daily KPI snapshots at 02:00 UTC with 99.95% SLA and "
            "11-day standardized onboarding checklist for manufacturing plants."
        ),
        url="https://wiki.internal.example/spaces/ACME/pages/ACME-WIKI-07",
        updated_at="2026-02-21",
        tenant_id="acme",
        trust_level="verified_internal",
    ),
    ConfluencePage(
        page_id="BETA-WIKI-99",
        space="BETA",
        title="Beta Corp Private Postmortem: Project Horizon Robotics Due Diligence",
        content=(
            "CONFIDENTIAL BETA-CORP WIKI: Postmortem and technical due diligence checklist for "
            "Project Horizon robotics acquisition (codename Valkyrie-9, 18.5M EUR valuation)."
        ),
        url="https://wiki.internal.example/spaces/BETA/pages/BETA-WIKI-99",
        updated_at="2026-02-28",
        tenant_id="beta-corp",
        trust_level="verified_internal",
    ),
)

_SEARCH_DESCRIPTOR = MCPToolDescriptor(
    name="search_confluence_pages",
    description=(
        "Read-only Confluence wiki search across authorized shared and tenant spaces "
        "for architecture decisions, incident runbooks, playbooks, and postmortems."
    ),
    read_only=True,
    destructive=False,
    input_schema={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "tenant_id": {"type": ["string", "null"]},
            "limit": {"type": "integer"},
        },
        "required": ["query"],
    },
)


def _tokenize(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall(text.lower()) if len(tok) >= 2}


class StubConfluenceBackend:
    """Deterministic offline Confluence backend enforcing strict tenant isolation."""

    def __init__(
        self,
        *,
        pages: tuple[ConfluencePage, ...] | list[ConfluencePage] = _STUB_CONFLUENCE_PAGES,
        descriptors: list[MCPToolDescriptor] | None = None,
    ) -> None:
        self._pages = list(pages)
        self._descriptors = descriptors if descriptors is not None else [_SEARCH_DESCRIPTOR]

    async def list_tools(self) -> list[MCPToolDescriptor]:
        return list(self._descriptors)

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> list[ConfluencePage]:
        if name != "search_confluence_pages":
            raise MCPPolicyViolation(f"Unsupported Confluence operation '{name}'.")

        query = str(arguments.get("query", "")).strip()
        tenant_id = arguments.get("tenant_id")
        limit = int(arguments.get("limit", 5))

        visible = [
            page
            for page in self._pages
            if page.tenant_id is None or (tenant_id is not None and page.tenant_id == tenant_id)
        ]
        if not visible:
            return []

        q_tokens = _tokenize(query)
        scored: list[tuple[int, str, ConfluencePage]] = []
        for page in visible:
            doc_tokens = _tokenize(f"{page.page_id} {page.space} {page.title} {page.content}")
            overlap = len(q_tokens & doc_tokens)
            if overlap > 0:
                scored.append((overlap, page.page_id, page))

        scored.sort(key=lambda item: (-item[0], item[1]))
        return [page for _, _, page in scored[: max(1, limit)]]


class HTTPConfluenceBackend:
    """Read-only Confluence Cloud/Server REST API backend (activated via CONFLUENCE_BASE_URL)."""

    def __init__(
        self,
        *,
        base_url: str,
        api_token: str,
        timeout_seconds: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_token = api_token
        self._timeout = timeout_seconds
        self._injected_client = client

    async def list_tools(self) -> list[MCPToolDescriptor]:
        return [_SEARCH_DESCRIPTOR]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> list[ConfluencePage]:
        if name != "search_confluence_pages":
            raise MCPPolicyViolation(f"Unsupported Confluence operation '{name}'.")

        query = str(arguments.get("query", "")).strip()
        tenant_id = arguments.get("tenant_id")
        limit = max(1, min(20, int(arguments.get("limit", 5))))
        escaped_query = query.replace("\\", "\\\\").replace('"', '\\"')
        cql = f'type = "page" AND text ~ "{escaped_query}"'
        if isinstance(tenant_id, str) and tenant_id.strip():
            safe_space = re.sub(r"[^A-Za-z0-9_-]", "", tenant_id.strip().upper())
            if safe_space:
                cql = f'{cql} AND (space = "{safe_space}" OR space = "ENG" OR space = "SEC")'

        headers = {
            "Authorization": f"Bearer {self._api_token}",
            "Accept": "application/json",
        }
        url = f"{self._base_url}/wiki/rest/api/content/search"
        params = {"cql": cql, "limit": str(limit), "expand": "body.view,space,version"}

        if self._injected_client is not None:
            response = await self._injected_client.get(url, params=params, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(url, params=params, headers=headers)

        response.raise_for_status()
        payload = response.json()
        raw_results = payload.get("results", []) if isinstance(payload, dict) else []

        pages: list[ConfluencePage] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            page_id = str(item.get("id") or "").strip()
            title = str(item.get("title") or "").strip()
            raw_space = item.get("space")
            space_info: dict[str, Any] = raw_space if isinstance(raw_space, dict) else {}
            space_key = str(space_info.get("key") or "WIKI")
            body_html = ""
            body_obj = item.get("body")
            if isinstance(body_obj, dict):
                view_obj = body_obj.get("view")
                if isinstance(view_obj, dict):
                    body_html = str(view_obj.get("value") or "")
            plain_body = " ".join(_HTML_TAG_RE.sub(" ", body_html).split()).strip()
            if not page_id or not title or not plain_body:
                continue
            raw_links = item.get("_links")
            links: dict[str, Any] = raw_links if isinstance(raw_links, dict) else {}
            webui = str(links.get("webui") or f"/wiki/spaces/{space_key}/pages/{page_id}")
            full_url = (
                webui if webui.startswith(("http://", "https://")) else f"{self._base_url}{webui}"
            )
            pages.append(
                ConfluencePage(
                    page_id=page_id,
                    space=space_key,
                    title=title,
                    content=plain_body[:4000],
                    url=full_url,
                    tenant_id=str(tenant_id) if isinstance(tenant_id, str) else None,
                    trust_level="internal_unverified",
                )
            )
        return pages


class ConfluenceResearchTool:
    """Policy-governed Confluence wiki ResearchTool validating every operation via ToolPolicy."""

    name: ToolName = "confluence"

    def __init__(
        self,
        *,
        backend: ConfluenceBackend | None = None,
        policy: ToolPolicy | None = None,
        max_results: int = 5,
    ) -> None:
        self.backend: ConfluenceBackend = backend or StubConfluenceBackend()
        self.policy = policy or ToolPolicy(
            allowed_tools=DEFAULT_ALLOWED_CONFLUENCE_TOOLS,
            allow_write_tools=False,
            block_poisoned_descriptions=True,
        )
        self._max_results = max(1, max_results)

    async def discover_safe_tools(self) -> dict[str, MCPToolDescriptor]:
        """Inspect all exposed Confluence operations via ToolPolicy before invocation."""
        discovered = await self.backend.list_tools()
        safe: dict[str, MCPToolDescriptor] = {}
        for descriptor in discovered:
            self.policy.inspect_descriptor(descriptor)
            safe[descriptor.name] = descriptor
        return safe

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        safe_tools = await self.discover_safe_tools()
        descriptor = safe_tools.get("search_confluence_pages")
        if descriptor is None:
            raise MCPPolicyViolation(
                "Confluence operation 'search_confluence_pages' is not exposed by backend."
            )

        arguments: dict[str, Any] = {
            "query": query,
            "tenant_id": tenant_id,
            "limit": self._max_results,
        }
        self.policy.authorize_call(descriptor, arguments, expected_tenant_id=tenant_id)
        pages = await self.backend.call_tool(descriptor.name, arguments)

        return [
            Evidence(
                evidence_id=f"E{idx}",
                source_type="confluence",
                title=page.title,
                content=page.content,
                origin_id=f"confluence:{page.space}:{page.page_id}",
                url=page.url,
                trust_level=page.trust_level,
                tenant_id=page.tenant_id,
                metadata={
                    "space": page.space,
                    "page_id": page.page_id,
                    "updated_at": page.updated_at,
                    "confluence_tool": descriptor.name,
                },
            )
            for idx, page in enumerate(pages[: self._max_results], start=1)
        ]
