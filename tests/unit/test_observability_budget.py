"""Unit tests for BudgetGuard ceilings and structured JSON audit logging."""

import json
import logging

import pytest

from enterprise_research_agent.graph import run_research
from enterprise_research_agent.llm import MockLLM
from enterprise_research_agent.observability import (
    AUDIT_LOGGER_NAME,
    configure_json_logging,
    emit_audit_event,
    redact_audit_details,
)
from enterprise_research_agent.schemas import LLMUsage
from enterprise_research_agent.security import BudgetExceededError, BudgetGuard


def test_budget_guard_enforces_step_and_token_ceilings() -> None:
    guard = BudgetGuard(max_steps=5, max_tokens=500, max_tool_calls=6)
    guard.check_steps(4, upcoming_steps=1)
    guard.check_tool_calls(0, upcoming_tool_calls=6)

    with pytest.raises(BudgetExceededError, match="step budget"):
        guard.check_steps(5, upcoming_steps=1)

    with pytest.raises(BudgetExceededError, match="Tool call budget"):
        guard.check_tool_calls(4, upcoming_tool_calls=3)

    unbounded_tools = BudgetGuard(max_steps=4, max_tokens=500)
    unbounded_tools.check_tool_calls(0, upcoming_tool_calls=10)

    assert guard.check_tokens([LLMUsage(input_tokens=200, output_tokens=150)]) == 350

    with pytest.raises(BudgetExceededError, match="Token budget"):
        guard.check_tokens(
            [
                LLMUsage(input_tokens=300, output_tokens=150),
                LLMUsage(input_tokens=100, output_tokens=50),
            ]
        )

    with pytest.raises(ValueError):
        BudgetGuard(max_steps=0)
    with pytest.raises(ValueError):
        BudgetGuard(max_tokens=0)
    with pytest.raises(ValueError):
        BudgetGuard(max_tool_calls=0)


def test_audit_redaction_preserves_token_metrics_and_masks_secrets() -> None:
    details = redact_audit_details(
        {
            "total_tokens": 420,
            "api_key": "super-secret",
            "password": "db-password",
            "raw_error": "Connection failed for postgresql://admin:topsecret@db:5432/prod",
            "leaked_header": "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig",
            "leaked_sk": "sk-ant-1234567890abcdef",
            "tool": "sql_query",
        }
    )

    assert details["total_tokens"] == 420
    assert details["tool"] == "sql_query"
    assert details["api_key"] == "[REDACTED]"
    assert details["password"] == "[REDACTED]"
    assert "topsecret" not in str(details["raw_error"])
    assert "eyJhbGciOiJIUzI1NiJ9" not in str(details["leaked_header"])
    assert "sk-ant-1234567890abcdef" not in str(details["leaked_sk"])


def test_emit_audit_event_writes_valid_json_to_logger(caplog: pytest.LogCaptureFixture) -> None:
    configure_json_logging("INFO")
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    with caplog.at_level(logging.INFO, logger=AUDIT_LOGGER_NAME):
        event = emit_audit_event(
            run_id="run-abc123",
            event_type="tool_executed",
            node="execute_tool:sql_query",
            tenant_id="acme",
            duration_ms=12.345,
            status="ok",
            details={"tool": "sql_query", "api_key": "should-never-log"},
        )

    assert event.duration_ms == 12.35
    assert event.details["api_key"] == "[REDACTED]"
    assert caplog.records
    logged = json.loads(caplog.records[-1].message)
    assert logged["run_id"] == "run-abc123"
    assert logged["details"]["api_key"] == "[REDACTED]"


async def test_graph_emits_full_audit_trail_and_enforces_budget_guard() -> None:
    result = await run_research(
        "Compara ventas de 2025 con documentos internos",
        llm=MockLLM(),
        tenant_id="acme",
    )

    event_types = [ev.event_type for ev in result.audit_trail]
    assert event_types[0] == "run_started"
    assert "router_planned" in event_types
    assert "tool_executed" in event_types
    assert "evidence_fused" in event_types
    assert "report_synthesized" in event_types
    assert "citations_validated" in event_types
    assert event_types[-1] == "run_completed"
    assert all(ev.run_id == result.run_id for ev in result.audit_trail)
    assert result.total_duration_ms >= 0.0

    with pytest.raises(BudgetExceededError, match="step budget"):
        await run_research(
            "Compara ventas de 2025 con documentos internos",
            llm=MockLLM(),
            budget_guard=BudgetGuard(max_steps=3, max_tokens=16_000),
        )

    with pytest.raises(BudgetExceededError, match="Token budget"):
        await run_research(
            "Compara ventas de 2025 con documentos internos",
            llm=MockLLM(),
            budget_guard=BudgetGuard(max_steps=10, max_tokens=5),
        )
