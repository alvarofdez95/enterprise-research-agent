"""Unit and HTTP integration tests for F8 deep research mode (multi-round + BudgetGuard)."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import TypeVar

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from enterprise_research_agent.api.app import create_app
from enterprise_research_agent.cli import main as cli_main
from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph import run_research, stream_research
from enterprise_research_agent.llm import MockLLM
from enterprise_research_agent.schemas import (
    Citation,
    LLMMessage,
    LLMUsage,
    ResearchPlan,
    ResearchReport,
    StructuredResult,
    TextResult,
    ToolName,
)
from enterprise_research_agent.security import BudgetExceededError, BudgetGuard
from enterprise_research_agent.tools import ResearchTool, StubResearchTool

TModel = TypeVar("TModel", bound=BaseModel)


class _ScriptedDeepLLM:
    """Fake LLM cycling through scripted plans and reports to test multi-round deep research."""

    def __init__(
        self,
        *,
        plans: Sequence[ResearchPlan],
        reports: Sequence[ResearchReport],
        tokens_per_call: int = 120,
    ) -> None:
        self.provider = "mock"
        self.model = "scripted-deep-v1"
        self._plans = list(plans)
        self._reports = list(reports)
        self._tokens_per_call = tokens_per_call
        self.plan_prompts: list[str] = []
        self.report_prompts: list[str] = []

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        del messages, temperature, max_tokens
        return TextResult(
            content="scripted",
            usage=LLMUsage(
                input_tokens=10,
                output_tokens=10,
                provider=self.provider,
                model=self.model,
            ),
        )

    async def generate_structured(
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        del temperature, max_tokens
        prompt = "\n".join(msg.content for msg in messages)
        if schema is ResearchPlan:
            self.plan_prompts.append(prompt)
            item: BaseModel = self._plans.pop(0) if len(self._plans) > 1 else self._plans[0]
        elif schema is ResearchReport:
            self.report_prompts.append(prompt)
            item = self._reports.pop(0) if len(self._reports) > 1 else self._reports[0]
        else:
            raise AssertionError(f"Unexpected schema {schema.__name__}")

        validated = schema.model_validate(item.model_dump())
        usage = LLMUsage(
            input_tokens=self._tokens_per_call // 2,
            output_tokens=self._tokens_per_call - (self._tokens_per_call // 2),
            provider=self.provider,
            model=self.model,
        )
        return StructuredResult[TModel](
            parsed=validated,
            usage=usage,
            raw_text=validated.model_dump_json(),
        )


def _make_tools() -> dict[ToolName, ResearchTool]:
    return {
        "sql_query": StubResearchTool(
            name="sql_query",
            title="Q4 Enterprise Cloud Revenue",
            content="Enterprise Cloud Q4 revenue reached 4.2M EUR (+18% YoY).",
            origin_id="sql:q4_revenue",
            trust_level="verified_internal",
        ),
        "rag": StubResearchTool(
            name="rag",
            title="Data Retention & Compliance SLA",
            content=(
                "Standard analytics logs follow a 90-day retention SLA under EU AI Act Art. 12."
            ),
            origin_id="rag:sla_policy",
            trust_level="verified_internal",
        ),
        "confluence": StubResearchTool(
            name="confluence",
            title="ADR-014 Multi-Region Failover Runbook",
            content="Failover target RTO is 15 minutes across eu-west and eu-central.",
            origin_id="confluence:adr-014",
            trust_level="verified_internal",
        ),
    }


def test_budget_guard_round_and_headroom_checks() -> None:
    guard = BudgetGuard(max_steps=8, max_tokens=1_000, max_tool_calls=4, max_rounds=2)

    guard.check_rounds(1, upcoming_rounds=1)
    with pytest.raises(BudgetExceededError, match="Research round budget exceeded"):
        guard.check_rounds(2, upcoming_rounds=1)

    with pytest.raises(ValueError, match="max_rounds must be positive"):
        BudgetGuard(max_rounds=0)

    usage_ok = [LLMUsage(input_tokens=200, output_tokens=100, provider="mock", model="m")]
    assert guard.remaining_tool_calls(2) == 2
    assert guard.can_afford_next_round(
        current_round=1,
        current_steps=4,
        current_tool_calls=2,
        usage_entries=usage_ok,
    ) == (True, None)

    ok_rounds, reason_rounds = guard.can_afford_next_round(
        current_round=2,
        current_steps=4,
        current_tool_calls=2,
        usage_entries=usage_ok,
    )
    assert ok_rounds is False
    assert reason_rounds is not None and "max_rounds" in reason_rounds

    ok_steps, reason_steps = guard.can_afford_next_round(
        current_round=1,
        current_steps=5,
        current_tool_calls=2,
        usage_entries=usage_ok,
    )
    assert ok_steps is False
    assert reason_steps is not None and "step budget" in reason_steps

    ok_tools, reason_tools = guard.can_afford_next_round(
        current_round=1,
        current_steps=4,
        current_tool_calls=4,
        usage_entries=usage_ok,
    )
    assert ok_tools is False
    assert reason_tools is not None and "tool call budget" in reason_tools

    usage_full = [LLMUsage(input_tokens=600, output_tokens=400, provider="mock", model="m")]
    ok_tokens, reason_tokens = guard.can_afford_next_round(
        current_round=1,
        current_steps=4,
        current_tool_calls=1,
        usage_entries=usage_full,
    )
    assert ok_tokens is False
    assert reason_tokens is not None and "token budget" in reason_tokens


async def test_deep_mode_triggers_second_round_when_limitations_detected() -> None:
    query = "Compare Q4 Enterprise Cloud revenue against our data retention SLA policy"
    round1_plan = ResearchPlan(
        query=query,
        tools=["sql_query"],
        sub_queries={"sql_query": "Q4 Enterprise Cloud revenue"},
        sub_questions=[
            "What was Q4 Enterprise Cloud revenue?",
            "What data retention SLA applies to analytics logs?",
        ],
        reasoning="Start by retrieving authoritative Q4 SQL revenue figures.",
    )
    round2_plan = ResearchPlan(
        query=query,
        tools=["rag"],
        sub_queries={"rag": "data retention SLA policy analytics logs"},
        sub_questions=["Verify exact analytics retention period in internal policy docs."],
        reasoning="Follow up on RAG policy documentation to resolve round-1 gap.",
    )
    round1_report = ResearchReport(
        query=query,
        executive_summary="Q4 revenue reached 4.2M EUR [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Q4 revenue reached 4.2M EUR.")],
        analysis="SQL metrics retrieved in round 1 [E1]; SLA policy still missing.",
        limitations=["Missing internal data retention SLA documentation for analytics logs."],
        cited_evidence_ids=["E1"],
    )
    round2_report = ResearchReport(
        query=query,
        executive_summary=(
            "Q4 revenue reached 4.2M EUR [E1] while analytics logs follow a 90-day SLA [E2]."
        ),
        key_findings=[
            Citation(evidence_id="E1", claim="Q4 revenue reached 4.2M EUR."),
            Citation(evidence_id="E2", claim="Analytics logs follow a 90-day retention SLA."),
        ],
        analysis="Consolidated multi-round findings grounded in [E1] and [E2].",
        limitations=[],
        cited_evidence_ids=["E1", "E2"],
    )
    fake_llm = _ScriptedDeepLLM(
        plans=[round1_plan, round2_plan],
        reports=[round1_report, round2_report],
    )

    result = await run_research(
        query,
        depth="deep",
        llm=fake_llm,
        tools=_make_tools(),
        budget_guard=BudgetGuard(max_steps=8, max_tokens=16_000, max_tool_calls=4, max_rounds=2),
    )

    assert result.depth == "deep"
    assert result.rounds_executed == 2
    assert result.steps_executed == 8
    assert result.tool_calls_executed == 2
    assert result.citation_validation.is_valid is True
    assert result.plan.tools == ["sql_query", "rag"]
    assert len(result.plan.sub_questions) == 3
    assert [ev.evidence_id for ev in result.evidence] == ["E1", "E2"]
    assert {ev.source_type for ev in result.evidence} == {"sql_query", "rag"}
    assert result.report.limitations == []
    assert len(fake_llm.plan_prompts) == 2
    assert "<previous_limitations>" in fake_llm.plan_prompts[1]
    assert "Missing internal data retention SLA" in fake_llm.plan_prompts[1]
    assert "Research depth: deep (round 2)" in fake_llm.report_prompts[1]

    deep_events = [ev for ev in result.audit_trail if ev.event_type == "deep_round_planned"]
    assert len(deep_events) == 1
    assert deep_events[0].node == "plan_followup"
    assert deep_events[0].details["round"] == 2
    assert deep_events[0].details["tools_selected"] == "rag"
    assert not any(ev.event_type == "deep_research_stopped" for ev in result.audit_trail)


async def test_deep_mode_skips_second_round_when_no_limitations_and_standard_never_loops() -> None:
    query = "Check Q4 revenue"
    plan = ResearchPlan(
        query=query,
        tools=["sql_query"],
        sub_queries={"sql_query": "Q4 revenue"},
        sub_questions=["What was Q4 revenue?"],
        reasoning="SQL covers Q4 revenue.",
    )
    complete_report = ResearchReport(
        query=query,
        executive_summary="Q4 revenue reached 4.2M EUR [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Q4 revenue reached 4.2M EUR.")],
        analysis="Complete evidence from [E1].",
        limitations=[],
        cited_evidence_ids=["E1"],
    )
    llm_complete = _ScriptedDeepLLM(plans=[plan], reports=[complete_report])

    deep_done = await run_research(
        query,
        depth="deep",
        llm=llm_complete,
        tools=_make_tools(),
    )
    assert deep_done.rounds_executed == 1
    assert deep_done.steps_executed == 4
    assert not any(ev.event_type == "deep_round_planned" for ev in deep_done.audit_trail)

    # Standard mode never launches round 2 even when limitations are non-empty.
    gap_report = complete_report.model_copy(update={"limitations": ["Missing forecast breakdown."]})
    llm_standard = _ScriptedDeepLLM(plans=[plan], reports=[gap_report])
    standard_result = await run_research(
        query,
        depth="standard",
        llm=llm_standard,
        tools=_make_tools(),
    )
    assert standard_result.depth == "standard"
    assert standard_result.rounds_executed == 1
    assert standard_result.steps_executed == 4
    assert not any(ev.event_type == "deep_round_planned" for ev in standard_result.audit_trail)


async def test_deep_mode_respects_budget_guard_max_rounds_steps_tools_and_tokens() -> None:
    query = "Investigate unresolved multi-source gaps"
    plan1 = ResearchPlan(
        query=query,
        tools=["sql_query"],
        sub_queries={"sql_query": "Q4 revenue"},
        sub_questions=["Angle 1", "Angle 2"],
        reasoning="Round 1 SQL.",
    )
    plan2 = ResearchPlan(
        query=query,
        tools=["rag", "confluence"],
        sub_queries={"rag": "SLA", "confluence": "ADR"},
        sub_questions=["Angle 3"],
        reasoning="Round 2 RAG + Confluence.",
    )
    persistent_gap_report = ResearchReport(
        query=query,
        executive_summary="Partial findings [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Partial evidence [E1].")],
        analysis="Gap remains even after synthesis [E1].",
        limitations=["Unresolved external audit benchmark still missing."],
        cited_evidence_ids=["E1"],
    )

    # 1. max_rounds=2 prevents infinite looping even when limitations persist after round 2.
    llm_loop = _ScriptedDeepLLM(
        plans=[plan1, plan2],
        reports=[persistent_gap_report, persistent_gap_report],
    )
    res_max_rounds = await run_research(
        query,
        depth="deep",
        llm=llm_loop,
        tools=_make_tools(),
        budget_guard=BudgetGuard(max_steps=12, max_tokens=16_000, max_tool_calls=6, max_rounds=2),
    )
    assert res_max_rounds.rounds_executed == 2
    assert res_max_rounds.steps_executed == 8
    stopped_events = [
        ev for ev in res_max_rounds.audit_trail if ev.event_type == "deep_research_stopped"
    ]
    assert len(stopped_events) == 1
    assert stopped_events[0].status == "ok"
    assert "max_rounds" in str(stopped_events[0].details.get("reason", ""))

    # 2. Tight max_steps=5 stops cleanly after round 1 without crashing.
    llm_steps = _ScriptedDeepLLM(plans=[plan1, plan2], reports=[persistent_gap_report])
    res_steps = await run_research(
        query,
        depth="deep",
        llm=llm_steps,
        tools=_make_tools(),
        budget_guard=BudgetGuard(max_steps=5, max_tokens=16_000, max_tool_calls=6, max_rounds=3),
    )
    assert res_steps.rounds_executed == 1
    assert res_steps.steps_executed == 4
    stopped_steps = [ev for ev in res_steps.audit_trail if ev.event_type == "deep_research_stopped"]
    assert len(stopped_steps) == 1
    assert stopped_steps[0].status == "warning"
    assert "step budget" in str(stopped_steps[0].details.get("reason", ""))

    # 3. Tight max_tool_calls=1 stops after round 1; max_tool_calls=2 clamps round 2 from 2 -> 1.
    llm_tools_zero = _ScriptedDeepLLM(plans=[plan1, plan2], reports=[persistent_gap_report])
    res_tools_zero = await run_research(
        query,
        depth="deep",
        llm=llm_tools_zero,
        tools=_make_tools(),
        budget_guard=BudgetGuard(max_steps=12, max_tokens=16_000, max_tool_calls=1, max_rounds=3),
    )
    assert res_tools_zero.rounds_executed == 1
    assert res_tools_zero.tool_calls_executed == 1

    llm_tools_clamp = _ScriptedDeepLLM(
        plans=[plan1, plan2],
        reports=[persistent_gap_report, persistent_gap_report],
    )
    res_tools_clamp = await run_research(
        query,
        depth="deep",
        llm=llm_tools_clamp,
        tools=_make_tools(),
        budget_guard=BudgetGuard(max_steps=12, max_tokens=16_000, max_tool_calls=2, max_rounds=2),
    )
    assert res_tools_clamp.rounds_executed == 2
    assert res_tools_clamp.tool_calls_executed == 2
    assert res_tools_clamp.plan.tools == ["sql_query", "rag"]

    # 4. Tight max_tokens raises BudgetExceededError when round 2 exceeds token ceiling.
    llm_tokens = _ScriptedDeepLLM(
        plans=[plan1, plan2],
        reports=[persistent_gap_report, persistent_gap_report],
        tokens_per_call=200,
    )
    with pytest.raises(BudgetExceededError, match="Token budget exceeded"):
        await run_research(
            query,
            depth="deep",
            llm=llm_tokens,
            tools=_make_tools(),
            budget_guard=BudgetGuard(max_steps=12, max_tokens=500, max_tool_calls=6, max_rounds=2),
        )


async def test_mock_llm_offline_deep_mode_run_and_stream() -> None:
    query = "Compare Q4 Enterprise Cloud revenue against our internal data retention SLA policy"

    run_res = await run_research(
        query,
        depth="deep",
        llm=MockLLM(),
        tools=_make_tools(),
        tenant_id="acme",
    )
    assert run_res.depth == "deep"
    assert run_res.rounds_executed == 2
    assert run_res.steps_executed == 8
    assert run_res.citation_validation.is_valid is True
    assert len(run_res.plan.sub_questions) >= 2
    assert run_res.report.limitations == []

    streamed = [
        event
        async for event in stream_research(
            query,
            depth="deep",
            llm=MockLLM(),
            tools=_make_tools(),
            tenant_id="acme",
        )
    ]
    event_types = [ev.event_type for ev in streamed]
    assert "router_planned" in event_types
    assert "deep_round_planned" in event_types
    assert event_types[-1] == "run_completed"
    completed_payload = streamed[-1].data
    assert completed_payload is not None
    result_dict = completed_payload["result"]
    assert result_dict["depth"] == "deep"
    assert result_dict["rounds_executed"] == 2


async def test_api_deep_research_endpoint_stream_history_and_graph(tmp_path: Path) -> None:
    api_key = "era_deep_test_key"
    settings = Settings(
        api_auth_keys=SecretStr(
            json.dumps([{"key_id": "acme-1", "key": api_key, "tenant_id": "acme"}])
        ),
        run_store_sqlite_path=str(tmp_path / "runs.db"),
    )
    app = create_app(settings=settings, llm=MockLLM(), tools=_make_tools())
    headers = {"Authorization": f"Bearer {api_key}"}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        graph_res = await client.get("/graph")
        assert graph_res.status_code == 200
        assert "plan_followup" in graph_res.json()["nodes"]

        bad_res = await client.post(
            "/research",
            headers=headers,
            json={"query": "Check revenue", "depth": "extreme"},
        )
        assert bad_res.status_code == 422

        res = await client.post(
            "/research",
            headers=headers,
            json={
                "query": "Compare Q4 revenue with internal retention policy",
                "depth": "deep",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["depth"] == "deep"
        assert body["rounds_executed"] == 2
        assert len(body["plan"]["sub_questions"]) >= 2
        assert body["citation_validation"]["is_valid"] is True

        detail_res = await client.get(f"/runs/{body['run_id']}", headers=headers)
        assert detail_res.status_code == 200
        detail = detail_res.json()
        assert detail["depth"] == "deep"
        assert detail["rounds_executed"] == 2

        stream_res = await client.post(
            "/research/stream",
            headers=headers,
            json={
                "query": "Compare Q4 revenue with internal retention policy",
                "depth": "deep",
            },
        )
        assert stream_res.status_code == 200
        assert "event: deep_round_planned" in stream_res.text
        assert "event: run_completed" in stream_res.text


def test_cli_supports_deep_depth_flag(capsys: pytest.CaptureFixture[str]) -> None:
    exit_code = cli_main(
        ["--depth", "deep", "--json", "Compare Q4 sales and internal SLA policies"]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["depth"] == "deep"
    assert payload["rounds_executed"] == 2
    assert len(payload["plan"]["sub_questions"]) >= 2
    assert payload["citation_validation"]["is_valid"] is True
