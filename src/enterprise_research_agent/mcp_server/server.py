"""Local Model Context Protocol (MCP v2) server exposing read-only business tools."""

from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

_READ_ONLY_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

_ACCOUNTS: tuple[dict[str, Any], ...] = (
    {
        "account": "ACME Industrial",
        "tenant_id": "acme",
        "region": "North",
        "nrr_pct": 114.0,
        "status": "renewed",
    },
    {
        "account": "Iberia Machine Tools",
        "tenant_id": "acme",
        "region": "North",
        "nrr_pct": 108.5,
        "status": "renewed",
    },
    {
        "account": "Sur Logistics Group",
        "tenant_id": "acme",
        "region": "South",
        "nrr_pct": 102.0,
        "status": "in_review",
    },
    {
        "account": "Beta Robotics GmbH",
        "tenant_id": "beta-corp",
        "region": "East",
        "nrr_pct": 121.0,
        "status": "renewed",
    },
)

_COMPLIANCE_REVIEWS: tuple[dict[str, Any], ...] = (
    {
        "review_id": "COMP-2026-01",
        "tenant_id": "acme",
        "account": "ACME Industrial",
        "framework": "EU AI Act Art. 50 + AESIA Guide 11",
        "status": "approved",
    },
    {
        "review_id": "COMP-2026-02",
        "tenant_id": "acme",
        "account": "Sur Logistics Group",
        "framework": "GDPR Art. 17 Vector Erasure Verification",
        "status": "pending_evidence",
    },
    {
        "review_id": "COMP-2026-09",
        "tenant_id": "beta-corp",
        "account": "Beta Robotics GmbH",
        "framework": "ISO 42001 + EU Data Residency",
        "status": "in_progress",
    },
)

_TICKETS: tuple[dict[str, Any], ...] = (
    {
        "ticket_id": "TKT-401",
        "tenant_id": "acme",
        "account": "ACME Industrial",
        "summary": "Verify 24h GDPR erasure receipt for plant operator contacts.",
        "priority": "high",
    },
    {
        "ticket_id": "TKT-402",
        "tenant_id": "acme",
        "account": "Sur Logistics Group",
        "summary": "Confirm AWS Frankfurt deployment before Q1 rollout.",
        "priority": "medium",
    },
    {
        "ticket_id": "TKT-901",
        "tenant_id": "beta-corp",
        "account": "Beta Robotics GmbH",
        "summary": "Private acquisition telemetry sandbox onboarding.",
        "priority": "high",
    },
)


def _filter_tenant(
    records: tuple[dict[str, Any], ...], tenant_id: str | None
) -> list[dict[str, Any]]:
    if tenant_id is None:
        return []
    return [row for row in records if row["tenant_id"] == tenant_id]


def create_business_mcp_server() -> MCPServer:
    """Instantiate the local read-only MCP v2 server with enterprise CRM and compliance tools."""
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
            return {
                "scope": "aggregated",
                "total_accounts": len(_ACCOUNTS),
                "avg_nrr_pct": round(
                    sum(float(a["nrr_pct"]) for a in _ACCOUNTS) / len(_ACCOUNTS), 1
                ),
            }
        rows = _filter_tenant(_ACCOUNTS, tenant_id)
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
            return {"scope": "aggregated", "total_reviews": len(_COMPLIANCE_REVIEWS)}
        return {"scope": tenant_id, "reviews": _filter_tenant(_COMPLIANCE_REVIEWS, tenant_id)}

    @server.tool(
        name="get_account_tickets",
        description="Return recent onboarding and security support tickets for a given account.",
        annotations=_READ_ONLY_ANNOTATIONS,
    )
    def get_account_tickets(
        account_name: str = "",
        tenant_id: str | None = None,
    ) -> dict[str, Any]:
        rows = _filter_tenant(_TICKETS, tenant_id)
        if account_name.strip():
            needle = account_name.strip().lower()
            rows = [r for r in rows if needle in str(r["account"]).lower()]
        return {"scope": tenant_id or "unscoped", "tickets": rows}

    return server
