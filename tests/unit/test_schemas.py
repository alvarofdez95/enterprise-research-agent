"""Unit tests for research domain and LLM message schemas."""

import pytest
from pydantic import ValidationError

from enterprise_research_agent.schemas import (
    Citation,
    Evidence,
    LLMMessage,
    LLMUsage,
    ResearchPlan,
    ResearchReport,
)


def test_llm_message_strips_and_rejects_blank() -> None:
    msg = LLMMessage(role="user", content="  Compare Q4 sales  ")
    assert msg.content == "Compare Q4 sales"

    with pytest.raises(ValidationError):
        LLMMessage(role="user", content="   ")


def test_llm_usage_computes_total_tokens() -> None:
    usage = LLMUsage(input_tokens=120, output_tokens=80, provider="anthropic", model="claude")
    assert usage.total_tokens == 200

    with pytest.raises(ValidationError):
        LLMUsage(input_tokens=-1)


def test_evidence_validates_web_url_and_preserves_security_metadata() -> None:
    web_ev = Evidence(
        evidence_id="E1",
        source_type="web_search",
        title="European AI Market 2026",
        content="Enterprise agent adoption grew rapidly across the EU.",
        origin_id="https://example.eu/report",
        url="https://example.eu/report",
        trust_level="external_untrusted",
    )
    assert web_ev.trust_level == "external_untrusted"

    rag_ev = Evidence(
        evidence_id="E2",
        source_type="rag",
        title="Internal HR Handbook",
        content="Retention policy summary.",
        origin_id="doc:hr_handbook.md#chunk-1",
        trust_level="internal_unverified",
        tenant_id="tenant-acme",
        data_subject_id="user-42",
    )
    assert rag_ev.tenant_id == "tenant-acme"
    assert rag_ev.data_subject_id == "user-42"

    with pytest.raises(ValidationError, match="http\\(s\\) URL"):
        Evidence(
            evidence_id="E3",
            source_type="web_search",
            title="Missing URL",
            content="Snippet without link",
            origin_id="web:missing",
        )

    with pytest.raises(ValidationError):
        Evidence(
            evidence_id="E0",
            source_type="rag",
            title="Bad ID",
            content="Zero-indexed ID is disallowed",
            origin_id="doc:bad",
        )


def test_research_plan_deduplicates_tools_and_checks_sub_queries() -> None:
    plan = ResearchPlan(
        query="Compare 2025 sales with EU trends",
        tools=["sql_query", "web_search", "sql_query"],
        sub_queries={"sql_query": "SELECT region, revenue FROM sales"},
        reasoning="Combine internal sales metrics with public market data.",
    )
    assert plan.tools == ["sql_query", "web_search"]

    with pytest.raises(ValidationError, match="unselected tools"):
        ResearchPlan(
            query="Internal policy question",
            tools=["rag"],
            sub_queries={"mcp": "lookup_ticket"},
            reasoning="RAG only",
        )


def test_research_report_syncs_citations_and_renders_markdown() -> None:
    ev1 = Evidence(
        evidence_id="E1",
        source_type="sql_query",
        title="2025 Regional Sales",
        content="North region grew 18%.",
        origin_id="sql:sales_2025",
        trust_level="verified_internal",
    )
    ev2 = Evidence(
        evidence_id="E2",
        source_type="web_search",
        title="EU Market Outlook",
        content="EU sector grew 12%.",
        origin_id="https://example.eu/outlook",
        url="https://example.eu/outlook",
        trust_level="external_untrusted",
    )

    report = ResearchReport(
        query="Compare regional sales against EU market growth",
        executive_summary="North region outperformed the EU average.",
        key_findings=[
            Citation(evidence_id="E1", claim="Internal North region sales grew 18%."),
            Citation(evidence_id="E2", claim="Average EU market growth was 12%."),
        ],
        analysis="Outperformance was driven by enterprise renewals.",
        contradictions=["Q3 forecast differed from actual bookings."],
        limitations=["Q4 external benchmarks are preliminary."],
    )

    assert report.cited_evidence_ids == ["E1", "E2"]

    rendered = report.to_markdown(evidence_map={"E1": ev1, "E2": ev2})
    assert "# Research Report: Compare regional sales against EU market growth" in rendered
    assert "[E1]" in rendered
    assert "https://example.eu/outlook" in rendered
    assert "## Contradictions & Gaps" in rendered
    assert "EU AI Act Art. 50" in rendered

    with pytest.raises(ValidationError, match="Invalid evidence_id"):
        ResearchReport(
            query="Invalid citation test",
            executive_summary="Summary",
            analysis="Analysis",
            cited_evidence_ids=["INVALID"],
        )
