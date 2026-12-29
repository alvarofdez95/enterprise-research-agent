"""Deterministic tenant-scoped business fixtures for the local demo MCP v2 server."""

from collections.abc import Sequence
from typing import Any

SAMPLE_ACCOUNTS: tuple[dict[str, Any], ...] = (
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

SAMPLE_COMPLIANCE_REVIEWS: tuple[dict[str, Any], ...] = (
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

SAMPLE_TICKETS: tuple[dict[str, Any], ...] = (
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


def filter_records_by_tenant(
    records: Sequence[dict[str, Any]],
    tenant_id: str | None,
) -> list[dict[str, Any]]:
    """Return only fixture records strictly matching the requested tenant_id."""
    if tenant_id is None:
        return []
    return [row for row in records if row["tenant_id"] == tenant_id]
