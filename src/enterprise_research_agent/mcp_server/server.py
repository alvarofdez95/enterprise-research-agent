"""Local Model Context Protocol (MCP v2) server exposing read-only business tools."""

from collections.abc import Sequence
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from enterprise_research_agent.mcp_server.fixtures import (
    SAMPLE_ACCOUNTS,
    SAMPLE_COMPLIANCE_REVIEWS,
    SAMPLE_TICKETS,
    filter_records_by_tenant,
)

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def create_business_mcp_server(
    *,
    accounts: Sequence[dict[str, Any]] = SAMPLE_ACCOUNTS,
    compliance_reviews: Sequence[dict[str, Any]] = SAMPLE_COMPLIANCE_REVIEWS,
    tickets: Sequence[dict[str, Any]] = SAMPLE_TICKETS,
) -> MCPServer:
    """Instantiate the local read-only MCP v2 server with enterprise CRM and compliance tools."""
    account_rows = tuple(accounts)
    review_rows = tuple(compliance_reviews)
    ticket_rows = tuple(tickets)

    server = MCPServer(
        name="enterprise-research-business-tools",
        instructions="Read-only business tools providing tenant-scoped CRM and compliance metrics.",
    )

    @server.tool(
        name="get_key_accounts",
        description="Return tenant-scoped key enterprise accounts, regions, and NRR metrics.",
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def get_key_accounts(
        tenant_id: str | None = None,
        region: str | None = None,
    ) -> dict[str, Any]:
        if tenant_id is None:
            avg_nrr = (
                round(sum(float(a["nrr_pct"]) for a in account_rows) / len(account_rows), 1)
                if account_rows
                else 0.0
            )
            return {
                "scope": "aggregated",
                "total_accounts": len(account_rows),
                "avg_nrr_pct": avg_nrr,
            }
        rows = filter_records_by_tenant(account_rows, tenant_id)
        if region is not None:
            rows = [r for r in rows if str(r["region"]).lower() == region.lower()]
        return {"scope": tenant_id, "accounts": rows}

    @server.tool(
        name="get_open_compliance_reviews",
        description="Return active EU AI Act, AESIA, and GDPR compliance reviews for a tenant.",
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def get_open_compliance_reviews(tenant_id: str | None = None) -> dict[str, Any]:
        if tenant_id is None:
            return {"scope": "aggregated", "total_reviews": len(review_rows)}
        return {"scope": tenant_id, "reviews": filter_records_by_tenant(review_rows, tenant_id)}

    @server.tool(
        name="get_account_tickets",
        description="Return recent onboarding and security support tickets for a given account.",
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def get_account_tickets(
        account_name: str = "",
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        rows = filter_records_by_tenant(ticket_rows, tenant_id)
        if account_name.strip():
            needle = account_name.strip().lower()
            rows = [r for r in rows if needle in str(r["account"]).lower()]
        return {"scope": tenant_id or "unscoped", "tickets": rows}

    return server
