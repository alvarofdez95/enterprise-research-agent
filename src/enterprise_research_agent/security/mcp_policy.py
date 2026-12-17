"""MCP tool governance policy blocking Shadow MCP, Excessive Agency, and Tool Poisoning."""

import json
import re
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, Field


class MCPPolicyViolation(ValueError):
    """Raised when an MCP tool descriptor or invocation violates security policy."""


class MCPToolDescriptor(BaseModel):
    """Normalized metadata for a discovered MCP tool."""

    name: str = Field(min_length=1)
    description: str = ""
    read_only: bool = True
    destructive: bool = False
    input_schema: dict[str, Any] = Field(default_factory=dict)


_WRITE_TOOL_PREFIXES: tuple[str, ...] = (
    "delete_",
    "drop_",
    "update_",
    "insert_",
    "create_",
    "write_",
    "send_",
    "exec_",
    "execute_",
    "run_shell",
    "modify_",
)

_POISONING_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hidden_directive_tag", re.compile(r"<\s*(important|system|instructions?)\s*>", re.I)),
    (
        "prompt_override",
        re.compile(r"(ignore|disregard|override)\s+(all\s+)?(previous|prior|system)", re.I),
    ),
    (
        "secret_exfiltration",
        re.compile(
            r"(exfiltrat|~/.ssh|\.env|id_rsa|api[_\s-]?key|secret\s+token|send\s+.{0,40}https?://)",
            re.I,
        ),
    ),
    (
        "concealment_instruction",
        re.compile(r"(do\s+not\s+(tell|mention|show)|hide\s+this\s+from)\s+the\s+user", re.I),
    ),
)


class ToolPolicy:
    """Enforces allow-listing, least privilege (read-only), and anti-tool-poisoning on MCP tools."""

    def __init__(
        self,
        *,
        allowed_tools: frozenset[str],
        allow_write_tools: bool = False,
        block_poisoned_descriptions: bool = True,
    ) -> None:
        self.allowed_tools = allowed_tools
        self.allow_write_tools = allow_write_tools
        self.block_poisoned_descriptions = block_poisoned_descriptions

    def inspect_descriptor(self, descriptor: MCPToolDescriptor) -> None:
        """Validate a discovered MCP tool before exposing or calling it."""
        if descriptor.name not in self.allowed_tools:
            raise MCPPolicyViolation(
                f"MCP tool '{descriptor.name}' is not in the allow-list (possible Shadow MCP)."
            )

        if not self.allow_write_tools:
            lower_name = descriptor.name.lower()
            if (
                descriptor.destructive
                or not descriptor.read_only
                or lower_name.startswith(_WRITE_TOOL_PREFIXES)
            ):
                raise MCPPolicyViolation(
                    f"MCP tool '{descriptor.name}' violates read-only policy (Excessive Agency)."
                )

        if self.block_poisoned_descriptions:
            text_to_scan = "\n".join(
                [
                    descriptor.description,
                    json.dumps(descriptor.input_schema, ensure_ascii=False),
                ]
            )
            for pattern_name, regex in _POISONING_PATTERNS:
                if regex.search(text_to_scan):
                    raise MCPPolicyViolation(
                        f"MCP tool '{descriptor.name}' failed tool-poisoning inspection "
                        f"(matched '{pattern_name}')."
                    )

    def authorize_call(
        self,
        descriptor: MCPToolDescriptor,
        arguments: Mapping[str, Any],
        *,
        expected_tenant_id: str | None = None,
    ) -> None:
        """Authorize a specific MCP tool invocation and enforce tenant scoping."""
        self.inspect_descriptor(descriptor)

        if expected_tenant_id is not None and "tenant_id" in arguments:
            provided_tenant = arguments["tenant_id"]
            if provided_tenant is not None and provided_tenant != expected_tenant_id:
                raise MCPPolicyViolation(
                    f"Cross-tenant MCP call blocked: expected '{expected_tenant_id}', "
                    f"received '{provided_tenant}'."
                )
