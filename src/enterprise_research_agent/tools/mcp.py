"""MCP v2 client adapters (in-process & remote StreamableHTTP) and policy-governed ResearchTool."""

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Protocol, runtime_checkable

import httpx2
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, Tool

from enterprise_research_agent.mcp_server.server import create_business_mcp_server
from enterprise_research_agent.schemas.research import Evidence, ToolName
from enterprise_research_agent.security.mcp_policy import (
    MCPPolicyViolation,
    MCPToolDescriptor,
    ToolPolicy,
)

DEFAULT_ALLOWED_MCP_TOOLS: frozenset[str] = frozenset(
    {"get_key_accounts", "get_open_compliance_reviews", "get_account_tickets"}
)


def _descriptor_from_mcp_tool(tool: Tool) -> MCPToolDescriptor:
    annotations = tool.annotations
    read_only = (
        bool(annotations.read_only_hint)
        if annotations and annotations.read_only_hint is not None
        else False
    )
    destructive = (
        bool(annotations.destructive_hint)
        if annotations and annotations.destructive_hint is not None
        else False
    )
    return MCPToolDescriptor(
        name=tool.name,
        description=tool.description or "",
        read_only=read_only,
        destructive=destructive,
        input_schema=dict(tool.input_schema or {}),
    )


def _extract_call_tool_payload(name: str, result: Any) -> dict[str, Any]:
    if not isinstance(result, CallToolResult):
        raise RuntimeError(f"MCP tool '{name}' returned unsupported interactive result.")
    if result.is_error:
        raise RuntimeError(f"MCP tool '{name}' reported an execution error.")
    if result.structured_content is not None:
        return dict(result.structured_content)

    text_blocks = [
        getattr(block, "text", "")
        for block in result.content
        if getattr(block, "type", None) == "text"
    ]
    joined = "\n".join(part for part in text_blocks if part).strip()
    if not joined:
        return {}
    try:
        parsed = json.loads(joined)
        return parsed if isinstance(parsed, dict) else {"result": parsed}
    except json.JSONDecodeError:
        return {"text": joined}


@runtime_checkable
class MCPBackend(Protocol):
    """Async contract abstracting in-process or remote MCP servers."""

    async def list_tools(self) -> list[MCPToolDescriptor]:
        """Discover available MCP tools and their metadata/annotations."""
        ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        """Invoke a named MCP tool with structured arguments."""
        ...


class InProcessMCPBackend:
    """MCPBackend running directly against an official MCP v2 MCPServer instance."""

    def __init__(self, server: MCPServer | None = None) -> None:
        self._server = server or create_business_mcp_server()

    async def list_tools(self) -> list[MCPToolDescriptor]:
        tools = await self._server.list_tools()
        return [_descriptor_from_mcp_tool(tool) for tool in tools]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        result = await self._server.call_tool(name, dict(arguments))
        return _extract_call_tool_payload(name, result)


class RemoteMCPBackend:
    """MCPBackend connecting to a remote MCP v2 server over Streamable HTTP transport."""

    def __init__(
        self,
        url: str,
        *,
        timeout_seconds: float = 15.0,
        headers: Mapping[str, str] | None = None,
        http_client: httpx2.AsyncClient | None = None,
    ) -> None:
        cleaned = url.strip()
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError(
                f"Invalid MCP_SERVER_URL {url!r}: must start with 'http://' or 'https://'."
            )
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")
        self.url = cleaned
        self._timeout_seconds = timeout_seconds
        self._headers = dict(headers) if headers else None
        self._injected_http_client = http_client

    @asynccontextmanager
    async def _open_session(self) -> AsyncIterator[ClientSession]:
        if self._injected_http_client is not None:
            async with (
                streamable_http_client(
                    self.url,
                    http_client=self._injected_http_client,
                ) as (read_stream, write_stream),
                ClientSession(
                    read_stream,
                    write_stream,
                    read_timeout_seconds=self._timeout_seconds,
                ) as session,
            ):
                await session.initialize()
                yield session
            return

        client_kwargs: dict[str, Any] = {
            "timeout": httpx2.Timeout(self._timeout_seconds, read=self._timeout_seconds),
        }
        if self._headers is not None:
            client_kwargs["headers"] = self._headers

        async with (
            httpx2.AsyncClient(**client_kwargs) as client,
            streamable_http_client(self.url, http_client=client) as (read_stream, write_stream),
            ClientSession(
                read_stream,
                write_stream,
                read_timeout_seconds=self._timeout_seconds,
            ) as session,
        ):
            await session.initialize()
            yield session

    async def list_tools(self) -> list[MCPToolDescriptor]:
        async with self._open_session() as session:
            result = await session.list_tools()
            return [_descriptor_from_mcp_tool(tool) for tool in result.tools]

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        async with self._open_session() as session:
            result = await session.call_tool(
                name,
                dict(arguments),
                read_timeout_seconds=self._timeout_seconds,
            )
            return _extract_call_tool_payload(name, result)


class MCPResearchTool:
    """ResearchTool discovering and invoking MCP tools under strict ToolPolicy governance."""

    name: ToolName = "mcp"

    def __init__(
        self,
        *,
        backend: MCPBackend | None = None,
        policy: ToolPolicy | None = None,
    ) -> None:
        self.backend: MCPBackend = backend or InProcessMCPBackend()
        self.policy = policy or ToolPolicy(
            allowed_tools=DEFAULT_ALLOWED_MCP_TOOLS,
            allow_write_tools=False,
            block_poisoned_descriptions=True,
        )

    def _select_calls(
        self,
        query: str,
        available: Mapping[str, MCPToolDescriptor],
        *,
        tenant_id: str | None,
    ) -> list[tuple[str, dict[str, Any]]]:
        normalized = query.lower()
        calls: list[tuple[str, dict[str, Any]]] = []

        if (
            any(w in normalized for w in ("compliance", "ai act", "gdpr", "rgpd", "aesia", "audit"))
            and "get_open_compliance_reviews" in available
        ):
            calls.append(("get_open_compliance_reviews", {"tenant_id": tenant_id}))

        if (
            any(w in normalized for w in ("ticket", "support", "soporte", "onboarding"))
            and "get_account_tickets" in available
        ):
            account_filter = "ACME" if "acme" in normalized else ""
            calls.append(
                (
                    "get_account_tickets",
                    {"account_name": account_filter, "tenant_id": tenant_id},
                )
            )

        if (
            not calls
            or any(w in normalized for w in ("account", "cuenta", "crm", "cliente", "nrr"))
        ) and "get_key_accounts" in available:
            region = "North" if ("north" in normalized or "norte" in normalized) else None
            args: dict[str, Any] = {"tenant_id": tenant_id}
            if region is not None:
                args["region"] = region
            calls.append(("get_key_accounts", args))

        return calls

    async def discover_safe_tools(self) -> dict[str, MCPToolDescriptor]:
        """List backend tools and reject any tool violating ToolPolicy (Shadow/Write/Poisoned)."""
        discovered = await self.backend.list_tools()
        safe: dict[str, MCPToolDescriptor] = {}
        for descriptor in discovered:
            self.policy.inspect_descriptor(descriptor)
            safe[descriptor.name] = descriptor
        return safe

    async def _execute_authorized_call(
        self,
        descriptor: MCPToolDescriptor,
        arguments: Mapping[str, Any],
        *,
        expected_tenant_id: str | None,
        evidence_id: str,
    ) -> Evidence:
        """Authorize a single MCP tool invocation, execute it, and wrap the payload as Evidence."""
        self.policy.authorize_call(
            descriptor,
            arguments,
            expected_tenant_id=expected_tenant_id,
        )
        payload = await self.backend.call_tool(descriptor.name, arguments)
        scope = expected_tenant_id or str(arguments.get("tenant_id") or "shared")
        return Evidence(
            evidence_id=evidence_id,
            source_type="mcp",
            title=f"MCP Tool Result: {descriptor.name}",
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            origin_id=f"mcp:{descriptor.name}:{scope}",
            trust_level="verified_internal",
            tenant_id=expected_tenant_id,
            metadata={"mcp_tool": descriptor.name},
        )

    async def invoke_tool(
        self,
        tool_name: str,
        arguments: Mapping[str, Any],
        *,
        expected_tenant_id: str | None = None,
    ) -> Evidence:
        """Authorize and execute a single named MCP tool call."""
        discovered = {tool.name: tool for tool in await self.backend.list_tools()}
        descriptor = discovered.get(tool_name)
        if descriptor is None:
            raise MCPPolicyViolation(f"MCP tool '{tool_name}' was not found on backend.")

        return await self._execute_authorized_call(
            descriptor,
            arguments,
            expected_tenant_id=expected_tenant_id,
            evidence_id="E1",
        )

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        safe_tools = await self.discover_safe_tools()
        planned_calls = self._select_calls(query, safe_tools, tenant_id=tenant_id)
        evidence_items: list[Evidence] = []
        for idx, (tool_name, arguments) in enumerate(planned_calls, start=1):
            evidence_items.append(
                await self._execute_authorized_call(
                    safe_tools[tool_name],
                    arguments,
                    expected_tenant_id=tenant_id,
                    evidence_id=f"E{idx}",
                )
            )
        return evidence_items
