"""MCP v2 client adapter and policy-governed ResearchTool implementation."""

import json
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult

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
        descriptors: list[MCPToolDescriptor] = []
        for tool in tools:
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
            descriptors.append(
                MCPToolDescriptor(
                    name=tool.name,
                    description=tool.description or "",
                    read_only=read_only,
                    destructive=destructive,
                    input_schema=dict(tool.input_schema or {}),
                )
            )
        return descriptors

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        result = await self._server.call_tool(name, dict(arguments))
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

        self.policy.authorize_call(
            descriptor,
            arguments,
            expected_tenant_id=expected_tenant_id,
        )
        payload = await self.backend.call_tool(tool_name, arguments)
        scope = expected_tenant_id or str(arguments.get("tenant_id") or "shared")
        return Evidence(
            evidence_id="E1",
            source_type="mcp",
            title=f"MCP Tool Result: {tool_name}",
            content=json.dumps(payload, indent=2, ensure_ascii=False),
            origin_id=f"mcp:{tool_name}:{scope}",
            trust_level="verified_internal",
            tenant_id=expected_tenant_id,
            metadata={"mcp_tool": tool_name},
        )

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        safe_tools = await self.discover_safe_tools()
        planned_calls = self._select_calls(query, safe_tools, tenant_id=tenant_id)
        evidence_items: list[Evidence] = []
        for idx, (tool_name, arguments) in enumerate(planned_calls, start=1):
            descriptor = safe_tools[tool_name]
            self.policy.authorize_call(descriptor, arguments, expected_tenant_id=tenant_id)
            payload = await self.backend.call_tool(tool_name, arguments)
            evidence_items.append(
                Evidence(
                    evidence_id=f"E{idx}",
                    source_type="mcp",
                    title=f"MCP Tool Result: {tool_name}",
                    content=json.dumps(payload, indent=2, ensure_ascii=False),
                    origin_id=f"mcp:{tool_name}:{tenant_id or 'shared'}",
                    trust_level="verified_internal",
                    tenant_id=tenant_id,
                    metadata={"mcp_tool": tool_name},
                )
            )
        return evidence_items
