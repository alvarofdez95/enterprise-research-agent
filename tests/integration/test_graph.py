"""Integration tests for the parallel LangGraph research pipeline."""

import asyncio
import time
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import BaseModel

from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph import build_research_graph, run_research, stream_research
from enterprise_research_agent.graph import builder as graph_builder_module
from enterprise_research_agent.llm import MockLLM
from enterprise_research_agent.schemas import (
    DEFAULT_AI_TRANSPARENCY_NOTICE,
    Citation,
    Evidence,
    LLMMessage,
    ResearchPlan,
    ResearchReport,
    StructuredResult,
    ToolName,
)
from enterprise_research_agent.security import BudgetExceededError, BudgetGuard
from enterprise_research_agent.tools import (
    ResearchTool,
    StubResearchTool,
    create_stub_tool_registry,
)


class _DelayedTool:
    def __init__(self, name: ToolName, delay_seconds: float, origin_id: str) -> None:
        self.name = name
        self._delay = delay_seconds
        self._origin_id = origin_id

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        await asyncio.sleep(self._delay)
        return [
            Evidence(
                evidence_id="E1",
                source_type=self.name,
                title=f"Result from {self.name}",
                content=f"Evidence for {query}",
                origin_id=self._origin_id,
                url="https://example.eu/delayed" if self.name == "web_search" else None,
                trust_level="external_untrusted"
                if self.name == "web_search"
                else "verified_internal",
                tenant_id=tenant_id,
            )
        ]


class _FailingTool:
    def __init__(self, name: ToolName) -> None:
        self.name = name

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        del query, tenant_id
        raise RuntimeError("Simulated upstream timeout")


async def test_graph_runs_multisource_tools_in_parallel_and_validates_citations() -> None:
    tools: dict[ToolName, ResearchTool] = {
        "sql_query": _DelayedTool("sql_query", 0.08, "sql:sales"),
        "web_search": _DelayedTool("web_search", 0.08, "https://example.eu/delayed"),
        "rag": _DelayedTool("rag", 0.08, "doc:memo"),
    }

    started = time.perf_counter()
    result = await run_research(
        "Compara ventas de 2025 con tendencias del mercado europeo y documentos internos",
        llm=MockLLM(),
        tools=tools,
        tenant_id="tenant-acme",
    )
    elapsed = time.perf_counter() - started

    assert result.plan.tools == ["sql_query", "web_search", "rag"]
    # 3 tools sleeping 80ms each should complete well under sequential 240ms when run concurrently.
    assert elapsed < 0.21
    assert len(result.evidence) == 3
    assert [ev.evidence_id for ev in result.evidence] == ["E1", "E2", "E3"]
    assert all(ev.tenant_id == "tenant-acme" for ev in result.evidence)
    assert result.citation_validation.is_valid is True
    assert result.errors == []
    assert result.total_tokens > 0
    assert result.steps_executed == 4  # router + fuse + synthesize + validate
    assert result.tool_calls_executed == 3  # 3 parallel tool invocations


async def test_graph_handles_partial_tool_failure_and_unregistered_tool_gracefully() -> None:
    registry = create_stub_tool_registry()
    registry["sql_query"] = _FailingTool("sql_query")
    del registry["mcp"]

    plan = ResearchPlan(
        query="Combine CRM, SQL, and internal docs",
        tools=["sql_query", "rag", "mcp"],
        reasoning="Test resilience on failed and missing tools.",
    )
    result = await run_research(
        "Combine CRM, SQL, and internal docs",
        llm=MockLLM(structured_responses={ResearchPlan: plan}),
        tools=registry,
    )

    assert len(result.evidence) == 1
    assert result.evidence[0].source_type == "rag"
    assert len(result.errors) == 2
    assert any("sql_query" in err and "Simulated upstream timeout" in err for err in result.errors)
    assert any("mcp" in err and "not registered" in err for err in result.errors)
    assert result.citation_validation.is_valid is True


async def test_graph_enforces_max_tools_per_query_cap() -> None:
    four_tool_plan = ResearchPlan(
        query="Check everything",
        tools=["sql_query", "web_search", "rag", "mcp"],
        sub_queries={
            "sql_query": "sales",
            "web_search": "market",
            "rag": "docs",
            "mcp": "crm",
        },
        reasoning="Requested all 4 sources.",
    )
    settings = Settings(max_tools_per_query=2)
    result = await run_research(
        "Check everything",
        llm=MockLLM(structured_responses={ResearchPlan: four_tool_plan}),
        tools=create_stub_tool_registry(),
        settings=settings,
    )

    assert result.plan.tools == ["sql_query", "web_search"]
    assert len(result.evidence) == 2


async def test_graph_flags_hallucinated_citations_from_llm() -> None:
    hallucinated_report = ResearchReport(
        query="Sales analysis",
        executive_summary="Based on [E1] and nonexistent [E99].",
        key_findings=[
            Citation(evidence_id="E1", claim="Valid finding."),
            Citation(evidence_id="E99", claim="Fabricated citation."),
        ],
        analysis="Fabricated analysis.",
    )
    result = await run_research(
        "Sales analysis",
        llm=MockLLM(structured_responses={ResearchReport: hallucinated_report}),
        tools={
            "rag": StubResearchTool(
                name="rag",
                title="Memo",
                content="Real memo.",
                origin_id="doc:real",
                trust_level="internal_unverified",
            ),
            "web_search": StubResearchTool(
                name="web_search",
                title="Web",
                content="Real web.",
                origin_id="https://example.eu/real",
                url="https://example.eu/real",
                trust_level="external_untrusted",
            ),
        },
    )

    assert result.citation_validation.is_valid is False
    assert any(
        issue.code == "unknown_evidence_id" and issue.evidence_id == "E99"
        for issue in result.citation_validation.issues
    )


async def test_graph_default_registry_uses_real_rag_with_tenant_isolation() -> None:
    acme_result = await run_research(
        "What internal documents mention Project Horizon acquisition or Q4 regional sales?",
        llm=MockLLM(),
        tenant_id="acme",
    )

    rag_evidence = [ev for ev in acme_result.evidence if ev.source_type == "rag"]
    assert rag_evidence
    assert all("beta_tenant_confidential" not in ev.origin_id for ev in rag_evidence)
    assert acme_result.citation_validation.is_valid is True

    beta_result = await run_research(
        "Check internal documents about Project Horizon German robotics acquisition",
        llm=MockLLM(),
        tenant_id="beta-corp",
    )
    assert any("beta_tenant_confidential" in ev.origin_id for ev in beta_result.evidence)


async def test_graph_runs_all_four_real_backends_in_parallel() -> None:
    result = await run_research(
        (
            "Compara nuestras ventas de 2025 por región con las tendencias del mercado europeo, "
            "los documentos internos y las cuentas CRM del cliente"
        ),
        llm=MockLLM(),
        tenant_id="acme",
    )

    assert set(result.plan.tools) == {"sql_query", "web_search", "rag", "mcp"}
    sources_returned = {ev.source_type for ev in result.evidence}
    assert sources_returned == {"sql_query", "web_search", "rag", "mcp"}
    assert result.citation_validation.is_valid is True
    assert result.errors == []
    joined_content = "\n".join(ev.content for ev in result.evidence)
    assert "4200000" in joined_content
    assert "ACME Industrial" in joined_content
    assert "Beta Robotics GmbH" not in joined_content
    assert "Project Horizon" not in joined_content


async def test_run_research_reuses_precompiled_graph_without_rebuilding_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    llm = MockLLM()
    tools = create_stub_tool_registry()
    compiled = build_research_graph(llm=llm, tools=tools)

    def _fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Should reuse the precompiled graph and tools.")

    monkeypatch.setattr(graph_builder_module, "create_tool_registry", _fail)
    monkeypatch.setattr(graph_builder_module, "build_research_graph", _fail)

    first = await run_research(
        "Compara ventas con documentos internos",
        llm=llm,
        tools=tools,
        graph=compiled,
    )
    second = await run_research(
        "Tendencias del mercado europeo",
        llm=llm,
        tools=tools,
        graph=compiled,
    )

    assert first.citation_validation.is_valid is True
    assert second.citation_validation.is_valid is True
    assert first.run_id != second.run_id


async def test_graph_times_out_slow_tool_and_completes_with_other_sources() -> None:
    tools: dict[ToolName, ResearchTool] = {
        "sql_query": _DelayedTool("sql_query", 0.3, "sql:slow"),
        "rag": _DelayedTool("rag", 0.01, "doc:fast"),
    }
    plan = ResearchPlan(
        query="Sales and internal docs",
        tools=["sql_query", "rag"],
        reasoning="Query SQL and RAG in parallel.",
    )

    result = await run_research(
        "Sales and internal docs",
        llm=MockLLM(structured_responses={ResearchPlan: plan}),
        tools=tools,
        settings=Settings(tool_timeout_seconds=0.05),
    )

    assert len(result.evidence) == 1
    assert result.evidence[0].source_type == "rag"
    assert any("sql_query" in err and "timed out" in err for err in result.errors)
    assert any(
        ev.event_type == "tool_failed"
        and ev.details.get("tool") == "sql_query"
        and ev.details.get("timed_out") is True
        for ev in result.audit_trail
    )
    assert result.citation_validation.is_valid is True


async def test_graph_uses_synthesis_max_tokens_setting() -> None:
    seen_max_tokens: dict[type[BaseModel], int] = {}

    class _SpyMockLLM(MockLLM):
        async def generate_structured[TModel: BaseModel](
            self,
            messages: Sequence[LLMMessage],
            schema: type[TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> StructuredResult[TModel]:
            seen_max_tokens[schema] = max_tokens
            return await super().generate_structured(
                messages,
                schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )

    await run_research(
        "Resume documentos internos",
        llm=_SpyMockLLM(),
        tools=create_stub_tool_registry(),
        settings=Settings(synthesis_max_tokens=6144),
    )

    assert seen_max_tokens[ResearchReport] == 6144


async def test_graph_high_max_tools_per_query_does_not_exhaust_step_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MAX_TOOLS_PER_QUERY", "6")
    settings = Settings()
    assert settings.max_tools_per_query == 6

    all_tools_plan = ResearchPlan(
        query="Cross-source research across all providers",
        tools=["sql_query", "web_search", "rag", "mcp"],
        reasoning="Fan out across all four registered sources.",
    )

    result = await run_research(
        "Cross-source research across all providers",
        llm=MockLLM(structured_responses={ResearchPlan: all_tools_plan}),
        tools=create_stub_tool_registry(),
        settings=settings,
    )

    assert result.steps_executed == 4
    assert result.tool_calls_executed == 4
    assert len(result.evidence) == 4
    assert result.citation_validation.is_valid is True

    # Even with the tightest valid sequential step budget (4), parallel fan-out still succeeds.
    tight_result = await run_research(
        "Cross-source research across all providers",
        llm=MockLLM(structured_responses={ResearchPlan: all_tools_plan}),
        tools=create_stub_tool_registry(),
        settings=Settings(max_tools_per_query=6, max_agent_steps=4),
    )
    assert tight_result.steps_executed == 4
    assert tight_result.tool_calls_executed == 4

    # Tool call budget remains enforced separately when explicitly tighter than selected tools.
    with pytest.raises(BudgetExceededError, match="Tool call budget"):
        await run_research(
            "Cross-source research across all providers",
            llm=MockLLM(structured_responses={ResearchPlan: all_tools_plan}),
            tools=create_stub_tool_registry(),
            settings=settings,
            budget_guard=BudgetGuard(max_steps=8, max_tokens=16_000, max_tool_calls=2),
        )


@pytest.mark.parametrize(
    "tampered_notice",
    [
        "",
        "Written solely by a human analyst without AI.",
    ],
)
async def test_graph_enforces_canonical_art50_notice_when_llm_tampers_or_clears_it(
    tampered_notice: str,
) -> None:
    tampered_report = ResearchReport(
        query="Sales analysis",
        executive_summary="Regional revenue grew [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Revenue grew.")],
        analysis="Confirmed by SQL evidence [E1].",
        generated_by_ai_notice=tampered_notice,
    )

    result = await run_research(
        "Compara ventas de 2025",
        llm=MockLLM(structured_responses={ResearchReport: tampered_report}),
        tools=create_stub_tool_registry(),
    )

    assert result.report.generated_by_ai_notice == DEFAULT_AI_TRANSPARENCY_NOTICE
    assert DEFAULT_AI_TRANSPARENCY_NOTICE in result.to_markdown()
    assert result.citation_validation.is_valid is True
    assert any(
        ev.event_type == "report_synthesized"
        and ev.status == "warning"
        and ev.details.get("notice_overridden") is True
        for ev in result.audit_trail
    )


async def test_graph_invalidates_unknown_inline_citations_in_analysis() -> None:
    report_with_bad_analysis_ref = ResearchReport(
        query="Sales analysis",
        executive_summary="Grounded summary [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Grounded finding.")],
        analysis="Analysis cites [E1, E88] even though only E1 exists.",
    )

    result = await run_research(
        "Compara ventas de 2025",
        llm=MockLLM(structured_responses={ResearchReport: report_with_bad_analysis_ref}),
        tools=create_stub_tool_registry(),
    )

    assert result.citation_validation.is_valid is False
    assert any(
        issue.code == "unknown_evidence_id"
        and issue.evidence_id == "E88"
        and "analysis" in issue.message
        for issue in result.citation_validation.issues
    )


async def test_graph_repairs_invalid_citations_once_and_audits_report_repaired() -> None:
    bad_first = ResearchReport(
        query="Sales analysis",
        executive_summary="Summary citing fabricated [E99].",
        key_findings=[Citation(evidence_id="E99", claim="Fabricated claim.")],
        analysis="Unverified analysis referencing [E99].",
    )
    fixed_second = ResearchReport(
        query="Sales analysis",
        executive_summary="Grounded summary based on [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Revenue grew in North.")],
        analysis="Confirmed directly by SQL evidence [E1].",
        generated_by_ai_notice="Tampered notice during repair",
    )
    seen_prompts: list[str] = []
    seen_max_tokens: list[int] = []

    class _RepairingLLM(MockLLM):
        def __init__(self) -> None:
            super().__init__()
            self._report_calls = 0

        async def generate_structured[TModel: BaseModel](
            self,
            messages: Sequence[LLMMessage],
            schema: type[TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> StructuredResult[TModel]:
            if schema is ResearchReport:
                self._report_calls += 1
                seen_prompts.append(messages[-1].content)
                seen_max_tokens.append(max_tokens)
                chosen = bad_first if self._report_calls == 1 else fixed_second
                usage = (
                    await super().generate_structured(
                        messages,
                        schema,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                ).usage
                return StructuredResult(parsed=schema.model_validate(chosen), usage=usage)
            return await super().generate_structured(
                messages,
                schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )

    result = await run_research(
        "Compara ventas de 2025",
        llm=_RepairingLLM(),
        tools=create_stub_tool_registry(),
        settings=Settings(synthesis_max_tokens=5120),
    )

    assert len(seen_prompts) == 2
    assert "unknown_evidence_id" in seen_prompts[1]
    assert "E99" in seen_prompts[1]
    assert seen_max_tokens == [5120, 5120]

    assert result.citation_validation.is_valid is True
    assert result.repair_attempts == 1
    assert result.steps_executed == 6  # router, fuse, synthesize, validate, repair, validate
    assert len(result.usage) == 3  # router + synthesize + repair_report
    assert result.report.generated_by_ai_notice == DEFAULT_AI_TRANSPARENCY_NOTICE

    repaired_events = [ev for ev in result.audit_trail if ev.event_type == "report_repaired"]
    assert len(repaired_events) == 1
    assert repaired_events[0].node == "repair_report"
    assert repaired_events[0].details.get("attempt") == 1
    assert repaired_events[0].details.get("notice_overridden") is True
    assert result.audit_trail[-1].event_type == "run_completed"
    assert result.audit_trail[-1].status == "ok"
    assert result.audit_trail[-1].details.get("repair_attempts") == 1


async def test_graph_stops_after_max_repair_attempts_and_marks_warning() -> None:
    always_bad = ResearchReport(
        query="Sales analysis",
        executive_summary="Always cites fabricated [E99].",
        key_findings=[Citation(evidence_id="E99", claim="Still fabricated.")],
        analysis="Still citing [E99].",
    )
    report_calls = 0

    class _AlwaysInvalidLLM(MockLLM):
        async def generate_structured[TModel: BaseModel](
            self,
            messages: Sequence[LLMMessage],
            schema: type[TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> StructuredResult[TModel]:
            nonlocal report_calls
            if schema is ResearchReport:
                report_calls += 1
                base = await super().generate_structured(
                    messages,
                    schema,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                return StructuredResult(
                    parsed=schema.model_validate(always_bad),
                    usage=base.usage,
                )
            return await super().generate_structured(
                messages,
                schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )

    result = await run_research(
        "Compara ventas de 2025",
        llm=_AlwaysInvalidLLM(),
        tools=create_stub_tool_registry(),
    )

    assert report_calls == 2  # 1 initial synthesis + 1 capped repair attempt
    assert result.repair_attempts == 1
    assert result.citation_validation.is_valid is False
    assert any(
        issue.code == "unknown_evidence_id" and issue.evidence_id == "E99"
        for issue in result.citation_validation.issues
    )
    assert sum(1 for ev in result.audit_trail if ev.event_type == "report_repaired") == 1
    assert result.audit_trail[-1].event_type == "run_completed"
    assert result.audit_trail[-1].status == "warning"

    # Repair step itself is still enforced against BudgetGuard step limits.
    with pytest.raises(BudgetExceededError, match="step budget"):
        await run_research(
            "Compara ventas de 2025",
            llm=_AlwaysInvalidLLM(),
            tools=create_stub_tool_registry(),
            budget_guard=BudgetGuard(max_steps=4, max_tokens=16_000),
        )


async def test_stream_research_emits_tool_failed_and_report_repaired_events() -> None:
    bad_first = ResearchReport(
        query="Sales analysis",
        executive_summary="Cites nonexistent [E99].",
        key_findings=[Citation(evidence_id="E99", claim="Fabricated.")],
        analysis="Fabricated [E99].",
    )
    fixed_second = ResearchReport(
        query="Sales analysis",
        executive_summary="Grounded in [E1].",
        key_findings=[Citation(evidence_id="E1", claim="Grounded.")],
        analysis="Verified in [E1].",
    )

    class _RepairingStreamLLM(MockLLM):
        def __init__(self) -> None:
            super().__init__()
            self._calls = 0

        async def generate_structured[TModel: BaseModel](
            self,
            messages: Sequence[LLMMessage],
            schema: type[TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> StructuredResult[TModel]:
            if schema is ResearchReport:
                self._calls += 1
                chosen = bad_first if self._calls == 1 else fixed_second
                base = await super().generate_structured(
                    messages, schema, temperature=temperature, max_tokens=max_tokens
                )
                return StructuredResult(parsed=schema.model_validate(chosen), usage=base.usage)
            return await super().generate_structured(
                messages, schema, temperature=temperature, max_tokens=max_tokens
            )

    registry = create_stub_tool_registry()
    registry["sql_query"] = _FailingTool("sql_query")

    events = [
        ev
        async for ev in stream_research(
            "Compara ventas de 2025 con documentos internos",
            llm=_RepairingStreamLLM(),
            tools=registry,
            tenant_id="acme",
        )
    ]
    event_types = [ev.event_type for ev in events]

    assert event_types[0] == "run_started"
    assert "router_planned" in event_types
    assert "tool_failed" in event_types
    assert "tool_executed" in event_types
    assert "evidence_fused" in event_types
    assert "report_ready" in event_types
    assert "report_repaired" in event_types
    assert event_types.count("citations_validated") == 2
    assert event_types[-1] == "run_completed"
    assert events[-1].data is not None
    assert events[-1].data["result"]["citation_validation"]["is_valid"] is True
