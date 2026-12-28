"""LangGraph StateGraph assembly and high-level async runner with auditability and budgets."""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.graph.state import ResearchState, ToolTaskState
from enterprise_research_agent.llm.errors import LLMError, LLMTimeoutError
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.observability.audit import (
    AuditEvent,
    AuditStatus,
    AuditValue,
    emit_audit_event,
    redact_audit_details,
)
from enterprise_research_agent.observability.metrics import MetricsRegistry
from enterprise_research_agent.observability.pricing import (
    PricingRates,
    estimate_token_cost_usd,
    estimate_usage_cost_usd,
    parse_model_pricing_json,
)
from enterprise_research_agent.observability.tracing import (
    normalize_trace_id,
    start_node_span,
)
from enterprise_research_agent.prompts.research import (
    build_followup_router_messages,
    build_repair_messages,
    build_router_messages,
    build_synthesis_messages,
)
from enterprise_research_agent.schemas.llm import LLMUsage
from enterprise_research_agent.schemas.research import (
    DEFAULT_AI_TRANSPARENCY_NOTICE,
    ConversationTurn,
    Evidence,
    ResearchDepth,
    ResearchPlan,
    ResearchReport,
    ToolName,
)
from enterprise_research_agent.security.budget_guard import BudgetExceededError, BudgetGuard
from enterprise_research_agent.security.mcp_policy import MCPPolicyViolation
from enterprise_research_agent.security.sql_guard import SQLPolicyViolation
from enterprise_research_agent.services.citations import (
    CitationValidationResult,
    validate_citations,
)
from enterprise_research_agent.services.evidence import fuse_evidence
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.registry import close_tool_registry, create_tool_registry

MAX_REPAIR_ATTEMPTS = 1
DEFAULT_FALLBACK_ORDER: tuple[ToolName, ...] = (
    "rag",
    "confluence",
    "web_search",
    "mcp",
    "sql_query",
)

StreamEventType = Literal[
    "run_started",
    "router_planned",
    "deep_round_planned",
    "deep_research_stopped",
    "tool_executed",
    "tool_failed",
    "tool_fallback_triggered",
    "evidence_fused",
    "report_token",
    "report_ready",
    "report_repaired",
    "citations_validated",
    "run_completed",
    "error",
]


class ResearchStreamEvent(BaseModel):
    """Server-Sent Event mirroring the AuditEvent contract with optional stage payload."""

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    run_id: str = Field(min_length=1)
    trace_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    event_type: StreamEventType
    node: str = Field(min_length=1)
    tenant_id: str | None = None
    duration_ms: float = Field(default=0.0, ge=0.0)
    status: AuditStatus = "ok"
    details: dict[str, AuditValue] = Field(default_factory=dict)
    data: dict[str, Any] | None = None

    def to_sse(self) -> str:
        """Serialize as a standards-compliant Server-Sent Event frame."""
        return f"id: {self.event_id}\nevent: {self.event_type}\ndata: {self.model_dump_json()}\n\n"


def _sanitize_stream_message(raw: str, *, fallback: str) -> str:
    cleaned = " ".join(raw.splitlines()).strip()
    if not cleaned or "traceback (most recent call last)" in cleaned.lower():
        return fallback
    redacted = str(redact_audit_details({"msg": cleaned})["msg"])
    return redacted[:400]


def _classify_stream_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, BudgetExceededError):
        return (
            "budget_exceeded",
            _sanitize_stream_message(str(exc), fallback="Agent execution budget exceeded."),
        )
    if isinstance(exc, (LLMTimeoutError, TimeoutError, httpx.TimeoutException)):
        return ("llm_timeout", "Upstream LLM provider timed out.")
    if isinstance(exc, LLMError):
        return ("llm_provider_error", "Upstream LLM provider error.")
    if isinstance(exc, MCPPolicyViolation):
        return (
            "mcp_policy_violation",
            _sanitize_stream_message(str(exc), fallback="MCP policy violation."),
        )
    if isinstance(exc, SQLPolicyViolation):
        return (
            "sql_policy_violation",
            _sanitize_stream_message(str(exc), fallback="SQL policy violation."),
        )
    return ("internal_server_error", "An unexpected internal error occurred.")


def _stream_event_from_audit(
    audit: AuditEvent,
    *,
    event_type: StreamEventType,
    data: dict[str, Any] | None = None,
) -> ResearchStreamEvent:
    return ResearchStreamEvent(
        event_id=audit.event_id,
        run_id=audit.run_id,
        trace_id=audit.trace_id,
        timestamp=audit.timestamp,
        event_type=event_type,
        node=audit.node,
        tenant_id=audit.tenant_id,
        duration_ms=audit.duration_ms,
        status=audit.status,
        details=dict(audit.details),
        data=data,
    )


class ResearchRunResult(BaseModel):
    """Typed result returned after executing the full research graph."""

    run_id: str
    trace_id: str = ""
    conversation_id: str | None = None
    depth: ResearchDepth = "standard"
    rounds_executed: int = Field(default=1, ge=1)
    query: str
    plan: ResearchPlan
    evidence: list[Evidence] = Field(default_factory=list)
    report: ResearchReport
    citation_validation: CitationValidationResult
    usage: list[LLMUsage] = Field(default_factory=list)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    errors: list[str] = Field(default_factory=list)
    steps_executed: int = Field(default=0, ge=0)
    tool_calls_executed: int = Field(default=0, ge=0)
    repair_attempts: int = Field(default=0, ge=0)
    total_duration_ms: float = Field(default=0.0, ge=0.0)
    audit_trail: list[AuditEvent] = Field(default_factory=list)

    @property
    def total_tokens(self) -> int:
        """Aggregate token usage across all LLM steps."""
        return sum(entry.total_tokens for entry in self.usage)

    def to_markdown(self) -> str:
        """Render the final report with resolved evidence sources."""
        evidence_map = {item.evidence_id: item for item in self.evidence}
        return self.report.to_markdown(evidence_map=evidence_map)


def _has_actionable_limitations(limitations: Sequence[str]) -> bool:
    return any(item.strip() for item in limitations)


def _merge_research_plans(
    base: ResearchPlan | None,
    followup: ResearchPlan,
    *,
    round_number: int,
) -> ResearchPlan:
    if base is None:
        return followup
    merged_tools = list(dict.fromkeys([*base.tools, *followup.tools]))
    merged_sub_queries: dict[ToolName, str] = {
        **base.sub_queries,
        **followup.sub_queries,
    }
    merged_sub_questions = [*base.sub_questions, *followup.sub_questions]
    merged_reasoning = f"{base.reasoning} [Round {round_number}] {followup.reasoning}"
    return ResearchPlan(
        query=base.query,
        tools=merged_tools,
        sub_queries=merged_sub_queries,
        sub_questions=merged_sub_questions,
        reasoning=merged_reasoning,
    )


def build_research_graph(
    *,
    llm: LLMClient,
    tools: Mapping[ToolName, ResearchTool],
    max_tools_per_query: int = 4,
    budget_guard: BudgetGuard | None = None,
    tool_timeout_seconds: float = 15.0,
    synthesis_max_tokens: int = 4096,
    max_repair_attempts: int = MAX_REPAIR_ATTEMPTS,
    max_deep_rounds: int | None = None,
    enable_fallback: bool = True,
    fallback_order: Sequence[ToolName] | None = None,
    metrics: MetricsRegistry | None = None,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
) -> CompiledStateGraph[ResearchState, None, Any, Any]:
    """Compile the multi-source research StateGraph with parallel tool fan-out and guardrails."""
    if max_repair_attempts < 0:
        raise ValueError("max_repair_attempts must be non-negative.")
    if max_deep_rounds is not None and max_deep_rounds <= 0:
        raise ValueError("max_deep_rounds must be positive.")
    guard = budget_guard or BudgetGuard()
    effective_max_rounds = (
        min(guard.max_rounds, max_deep_rounds) if max_deep_rounds is not None else guard.max_rounds
    )
    active_fallback_order = tuple(fallback_order) if fallback_order else DEFAULT_FALLBACK_ORDER

    def _record_llm_usage(usage_entry: LLMUsage) -> float:
        cost = estimate_token_cost_usd(
            provider=usage_entry.provider,
            model=usage_entry.model,
            input_tokens=usage_entry.input_tokens,
            output_tokens=usage_entry.output_tokens,
            pricing_overrides=pricing_overrides,
        )
        if metrics is not None:
            metrics.record_tokens_and_cost(
                provider=usage_entry.provider,
                model=usage_entry.model,
                input_tokens=usage_entry.input_tokens,
                output_tokens=usage_entry.output_tokens,
                cost_usd=cost,
            )
        return cost

    async def router_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        with start_node_span(
            "research.node.router",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "router",
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_steps(state["steps_executed"], upcoming_steps=1)

            messages = build_router_messages(
                state["query"],
                available_tools=list(tools.keys()),
                conversation_history=state["conversation_history"],
                depth=state["depth"],
            )
            result = await llm.generate_structured(messages, ResearchPlan)
            plan = result.parsed

            if len(plan.tools) > max_tools_per_query:
                allowed_tools = plan.tools[:max_tools_per_query]
                plan = ResearchPlan(
                    query=plan.query,
                    tools=allowed_tools,
                    sub_queries={
                        tool: query_text
                        for tool, query_text in plan.sub_queries.items()
                        if tool in allowed_tools
                    },
                    sub_questions=plan.sub_questions,
                    reasoning=plan.reasoning,
                )

            guard.check_tool_calls(
                state["tool_calls_executed"],
                upcoming_tool_calls=len(plan.tools),
            )
            guard.check_tokens([*state["usage"], result.usage])
            _record_llm_usage(result.usage)
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
            span.set_attribute("era.tool_count", len(plan.tools))
            span.set_attribute("era.depth", state["depth"])
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="router_planned",
                node="router",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={
                    "depth": state["depth"],
                    "round": 1,
                    "tools_selected": ",".join(plan.tools),
                    "tool_count": len(plan.tools),
                    "sub_question_count": len(plan.sub_questions),
                    "total_tokens": result.usage.total_tokens,
                    "provider": result.usage.provider,
                    "model": result.usage.model,
                },
            )
            return {
                "plan": plan,
                "active_plan": plan,
                "research_round": 1,
                "usage": [result.usage],
                "steps_executed": 1,
                "audit_trail": [event],
            }

    def fan_out_tools(state: ResearchState) -> list[Send] | str:
        plan = state["active_plan"] or state["plan"]
        if plan is None or not plan.tools:
            return "fuse_evidence"

        return [
            Send(
                "execute_tool",
                ToolTaskState(
                    run_id=state["run_id"],
                    trace_id=state["trace_id"],
                    tool_name=tool_name,
                    sub_query=plan.sub_queries.get(tool_name, state["query"]),
                    tenant_id=state["tenant_id"],
                ),
            )
            for tool_name in plan.tools
        ]

    async def execute_tool_node(state: ToolTaskState) -> dict[str, Any]:
        started = time.perf_counter()
        tool_name = state["tool_name"]
        trace_id = state["trace_id"]
        with start_node_span(
            f"research.node.execute_tool.{tool_name}",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": f"execute_tool:{tool_name}",
                "era.tool": tool_name,
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            tool = tools.get(tool_name)
            if tool is None:
                duration_ms = (time.perf_counter() - started) * 1000.0
                message = f"Tool '{tool_name}' is not registered."
                if metrics is not None:
                    metrics.record_tool_execution(
                        tool=tool_name,
                        duration_ms=duration_ms,
                        status="warning",
                    )
                event = emit_audit_event(
                    run_id=state["run_id"],
                    trace_id=trace_id,
                    event_type="tool_failed",
                    node=f"execute_tool:{tool_name}",
                    tenant_id=state["tenant_id"],
                    duration_ms=duration_ms,
                    status="warning",
                    details={"tool": tool_name, "error": message},
                )
                return {
                    "errors": [message],
                    "tool_calls_executed": 1,
                    "audit_trail": [event],
                }

            try:
                async with asyncio.timeout(tool_timeout_seconds):
                    items = await tool.run(state["sub_query"], tenant_id=state["tenant_id"])
            except TimeoutError as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                span.record_error(exc)
                message = f"Tool '{tool_name}' timed out after {tool_timeout_seconds}s."
                if metrics is not None:
                    metrics.record_tool_execution(
                        tool=tool_name,
                        duration_ms=duration_ms,
                        status="error",
                    )
                event = emit_audit_event(
                    run_id=state["run_id"],
                    trace_id=trace_id,
                    event_type="tool_failed",
                    node=f"execute_tool:{tool_name}",
                    tenant_id=state["tenant_id"],
                    duration_ms=duration_ms,
                    status="error",
                    details={"tool": tool_name, "error": message, "timed_out": True},
                )
                return {
                    "errors": [message],
                    "tool_calls_executed": 1,
                    "audit_trail": [event],
                }
            except Exception as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                span.record_error(exc)
                message = f"Tool '{tool_name}' failed: {exc}"
                if metrics is not None:
                    metrics.record_tool_execution(
                        tool=tool_name,
                        duration_ms=duration_ms,
                        status="error",
                    )
                event = emit_audit_event(
                    run_id=state["run_id"],
                    trace_id=trace_id,
                    event_type="tool_failed",
                    node=f"execute_tool:{tool_name}",
                    tenant_id=state["tenant_id"],
                    duration_ms=duration_ms,
                    status="error",
                    details={"tool": tool_name, "error": str(exc)},
                )
                return {
                    "errors": [message],
                    "tool_calls_executed": 1,
                    "audit_trail": [event],
                }

            duration_ms = (time.perf_counter() - started) * 1000.0
            span.set_attribute("era.evidence_count", len(items))
            if metrics is not None:
                metrics.record_tool_execution(
                    tool=tool_name,
                    duration_ms=duration_ms,
                    status="ok",
                )
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="tool_executed",
                node=f"execute_tool:{tool_name}",
                tenant_id=state["tenant_id"],
                duration_ms=duration_ms,
                details={"tool": tool_name, "evidence_count": len(items)},
            )
            return {
                "raw_evidence": items,
                "tool_calls_executed": 1,
                "audit_trail": [event],
            }

    def _select_fallback_tool(state: ResearchState) -> ToolName | None:
        plan = state["plan"]
        tried = set(plan.tools) if plan is not None else set()
        for candidate in active_fallback_order:
            if candidate in tools and candidate not in tried:
                return candidate
        for registered_name in tools:
            if registered_name not in tried:
                return registered_name
        return None

    def route_after_fusion(state: ResearchState) -> str:
        if (
            enable_fallback
            and not state["fused_evidence"]
            and not state["fallback_attempted"]
            and _select_fallback_tool(state) is not None
        ):
            return "fallback_tool"
        return "synthesize"

    async def fallback_tool_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        fallback_name = _select_fallback_tool(state)
        original_tools = ",".join(state["plan"].tools) if state["plan"] is not None else ""
        if fallback_name is None:
            return {"fallback_attempted": True}

        with start_node_span(
            f"research.node.fallback_tool.{fallback_name}",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": f"fallback_tool:{fallback_name}",
                "era.tool": fallback_name,
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            try:
                guard.check_tool_calls(state["tool_calls_executed"], upcoming_tool_calls=1)
            except BudgetExceededError as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                event = emit_audit_event(
                    run_id=state["run_id"],
                    trace_id=trace_id,
                    event_type="tool_fallback_triggered",
                    node=f"fallback_tool:{fallback_name}",
                    tenant_id=state["tenant_id"],
                    duration_ms=duration_ms,
                    status="warning",
                    details={
                        "original_tools": original_tools,
                        "fallback_tool": fallback_name,
                        "skipped_reason": str(exc),
                        "evidence_count": 0,
                    },
                )
                return {"fallback_attempted": True, "audit_trail": [event]}

            tool = tools[fallback_name]
            try:
                async with asyncio.timeout(tool_timeout_seconds):
                    items = await tool.run(state["query"], tenant_id=state["tenant_id"])
            except Exception as exc:
                duration_ms = (time.perf_counter() - started) * 1000.0
                span.record_error(exc)
                if metrics is not None:
                    metrics.record_tool_execution(
                        tool=fallback_name,
                        duration_ms=duration_ms,
                        status="error",
                    )
                message = f"Fallback tool '{fallback_name}' failed: {exc}"
                event = emit_audit_event(
                    run_id=state["run_id"],
                    trace_id=trace_id,
                    event_type="tool_fallback_triggered",
                    node=f"fallback_tool:{fallback_name}",
                    tenant_id=state["tenant_id"],
                    duration_ms=duration_ms,
                    status="warning",
                    details={
                        "original_tools": original_tools,
                        "fallback_tool": fallback_name,
                        "evidence_count": 0,
                        "error": str(exc),
                    },
                )
                return {
                    "fallback_attempted": True,
                    "errors": [message],
                    "tool_calls_executed": 1,
                    "audit_trail": [event],
                }

            duration_ms = (time.perf_counter() - started) * 1000.0
            span.set_attribute("era.evidence_count", len(items))
            if metrics is not None:
                metrics.record_tool_execution(
                    tool=fallback_name,
                    duration_ms=duration_ms,
                    status="ok",
                )
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="tool_fallback_triggered",
                node=f"fallback_tool:{fallback_name}",
                tenant_id=state["tenant_id"],
                duration_ms=duration_ms,
                status="ok" if items else "warning",
                details={
                    "original_tools": original_tools,
                    "fallback_tool": fallback_name,
                    "evidence_count": len(items),
                },
            )
            return {
                "raw_evidence": items,
                "fallback_attempted": True,
                "tool_calls_executed": 1,
                "audit_trail": [event],
            }

    def fuse_evidence_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        with start_node_span(
            "research.node.fuse_evidence",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "fuse_evidence",
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_steps(state["steps_executed"], upcoming_steps=1)
            fused = fuse_evidence(state["raw_evidence"])
            span.set_attribute("era.raw_evidence_count", len(state["raw_evidence"]))
            span.set_attribute("era.fused_evidence_count", len(fused))
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="evidence_fused",
                node="fuse_evidence",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={
                    "raw_count": len(state["raw_evidence"]),
                    "fused_count": len(fused),
                },
            )
            return {
                "fused_evidence": fused,
                "steps_executed": 1,
                "audit_trail": [event],
            }

    async def synthesize_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        with start_node_span(
            "research.node.synthesize",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "synthesize",
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_steps(state["steps_executed"], upcoming_steps=1)

            plan = state["plan"]
            previous_report = state["report"]
            messages = build_synthesis_messages(
                state["query"],
                state["fused_evidence"],
                errors=state["errors"],
                conversation_history=state["conversation_history"],
                depth=state["depth"],
                research_round=state["research_round"],
                sub_questions=plan.sub_questions if plan is not None else (),
                previous_limitations=(
                    previous_report.limitations
                    if previous_report is not None and state["research_round"] > 1
                    else ()
                ),
            )
            result = await llm.generate_structured(
                messages,
                ResearchReport,
                max_tokens=synthesis_max_tokens,
            )
            raw_report = result.parsed
            notice_overridden = raw_report.generated_by_ai_notice != DEFAULT_AI_TRANSPARENCY_NOTICE
            enforced_report = raw_report.with_canonical_ai_notice()

            total_tokens = guard.check_tokens([*state["usage"], result.usage])
            _record_llm_usage(result.usage)
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
            span.set_attribute("era.research_round", state["research_round"])
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="report_synthesized",
                node="synthesize",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                status="warning" if notice_overridden else "ok",
                details={
                    "round": state["research_round"],
                    "cited_count": len(enforced_report.cited_evidence_ids),
                    "limitations_count": len(enforced_report.limitations),
                    "notice_overridden": notice_overridden,
                    "total_tokens": total_tokens,
                    "provider": result.usage.provider,
                    "model": result.usage.model,
                },
            )
            return {
                "report": enforced_report,
                "usage": [result.usage],
                "steps_executed": 1,
                "audit_trail": [event],
            }

    def validate_citations_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        with start_node_span(
            "research.node.validate_citations",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "validate_citations",
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_steps(state["steps_executed"], upcoming_steps=1)
            report = state["report"]
            if report is None:
                raise RuntimeError("ResearchReport missing before citation validation.")
            validation = validate_citations(report, state["fused_evidence"])
            span.set_attribute("era.citations_valid", validation.is_valid)
            span.set_attribute("era.citation_issue_count", len(validation.issues))
            if metrics is not None:
                metrics.record_citation_validation(
                    is_valid=validation.is_valid,
                    issue_codes=[issue.code for issue in validation.issues],
                )
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="citations_validated",
                node="validate_citations",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                status="ok" if validation.is_valid else "warning",
                details={
                    "round": state["research_round"],
                    "is_valid": validation.is_valid,
                    "valid_cited_count": len(validation.valid_cited_ids),
                    "issue_count": len(validation.issues),
                    "limitations_count": len(report.limitations),
                    "repair_attempt": state["repair_attempts"],
                },
            )
            return {
                "citation_validation": validation,
                "steps_executed": 1,
                "audit_trail": [event],
            }

    def route_after_validation(state: ResearchState) -> str:
        validation = state["citation_validation"]
        if (
            validation is not None
            and not validation.is_valid
            and state["repair_attempts"] < max_repair_attempts
        ):
            return "repair_report"

        report = state["report"]
        if (
            state["depth"] == "deep"
            and report is not None
            and _has_actionable_limitations(report.limitations)
        ):
            affordable, _ = guard.can_afford_next_round(
                current_round=state["research_round"],
                current_steps=state["steps_executed"],
                current_tool_calls=state["tool_calls_executed"],
                usage_entries=state["usage"],
                max_rounds_override=effective_max_rounds,
            )
            if affordable:
                return "plan_followup"
        return END

    async def plan_followup_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        next_round = state["research_round"] + 1
        with start_node_span(
            "research.node.plan_followup",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "plan_followup",
                "era.research_round": next_round,
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_rounds(state["research_round"], upcoming_rounds=1)
            guard.check_steps(state["steps_executed"], upcoming_steps=1)

            previous_report = state["report"]
            limitations = list(previous_report.limitations) if previous_report is not None else []
            messages = build_followup_router_messages(
                state["query"],
                available_tools=list(tools.keys()),
                previous_plan=state["plan"],
                existing_evidence=state["fused_evidence"],
                limitations=limitations,
                research_round=next_round,
                max_rounds=effective_max_rounds,
                conversation_history=state["conversation_history"],
            )
            result = await llm.generate_structured(messages, ResearchPlan)
            followup_plan = result.parsed

            remaining_tools = guard.remaining_tool_calls(state["tool_calls_executed"])
            tool_cap = (
                min(max_tools_per_query, remaining_tools)
                if remaining_tools is not None
                else max_tools_per_query
            )
            if tool_cap >= 1 and len(followup_plan.tools) > tool_cap:
                allowed_tools = followup_plan.tools[:tool_cap]
                followup_plan = ResearchPlan(
                    query=followup_plan.query,
                    tools=allowed_tools,
                    sub_queries={
                        tool: query_text
                        for tool, query_text in followup_plan.sub_queries.items()
                        if tool in allowed_tools
                    },
                    sub_questions=followup_plan.sub_questions,
                    reasoning=followup_plan.reasoning,
                )

            guard.check_tool_calls(
                state["tool_calls_executed"],
                upcoming_tool_calls=len(followup_plan.tools),
            )
            total_tokens = guard.check_tokens([*state["usage"], result.usage])
            _record_llm_usage(result.usage)
            merged_plan = _merge_research_plans(
                state["plan"],
                followup_plan,
                round_number=next_round,
            )
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
            span.set_attribute("era.tool_count", len(followup_plan.tools))
            span.set_attribute("era.sub_question_count", len(followup_plan.sub_questions))
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="deep_round_planned",
                node="plan_followup",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                details={
                    "round": next_round,
                    "max_rounds": effective_max_rounds,
                    "tools_selected": ",".join(followup_plan.tools),
                    "tool_count": len(followup_plan.tools),
                    "sub_question_count": len(followup_plan.sub_questions),
                    "limitations_count": len(limitations),
                    "total_tokens": total_tokens,
                    "provider": result.usage.provider,
                    "model": result.usage.model,
                },
            )
            return {
                "plan": merged_plan,
                "active_plan": followup_plan,
                "research_round": next_round,
                "usage": [result.usage],
                "steps_executed": 1,
                "audit_trail": [event],
            }

    async def repair_report_node(state: ResearchState) -> dict[str, Any]:
        started = time.perf_counter()
        trace_id = state["trace_id"]
        with start_node_span(
            "research.node.repair_report",
            trace_id=trace_id,
            attributes={
                "era.run_id": state["run_id"],
                "era.node": "repair_report",
                "era.tenant_id": state["tenant_id"],
            },
        ) as span:
            guard.check_steps(state["steps_executed"], upcoming_steps=1)

            previous_report = state["report"]
            previous_validation = state["citation_validation"]
            if previous_report is None or previous_validation is None:
                raise RuntimeError("Report and citation validation are required before repair.")

            attempt = state["repair_attempts"] + 1
            messages = build_repair_messages(
                state["query"],
                state["fused_evidence"],
                previous_report,
                previous_validation.issues,
                errors=state["errors"],
            )
            result = await llm.generate_structured(
                messages,
                ResearchReport,
                max_tokens=synthesis_max_tokens,
            )
            raw_report = result.parsed
            notice_overridden = raw_report.generated_by_ai_notice != DEFAULT_AI_TRANSPARENCY_NOTICE
            enforced_report = raw_report.with_canonical_ai_notice()

            total_tokens = guard.check_tokens([*state["usage"], result.usage])
            _record_llm_usage(result.usage)
            span.set_attribute("era.repair_attempt", attempt)
            span.set_attribute("gen_ai.usage.input_tokens", result.usage.input_tokens)
            span.set_attribute("gen_ai.usage.output_tokens", result.usage.output_tokens)
            event = emit_audit_event(
                run_id=state["run_id"],
                trace_id=trace_id,
                event_type="report_repaired",
                node="repair_report",
                tenant_id=state["tenant_id"],
                duration_ms=(time.perf_counter() - started) * 1000.0,
                status="warning" if notice_overridden else "ok",
                details={
                    "attempt": attempt,
                    "previous_issue_count": len(previous_validation.issues),
                    "cited_count": len(enforced_report.cited_evidence_ids),
                    "notice_overridden": notice_overridden,
                    "total_tokens": total_tokens,
                    "provider": result.usage.provider,
                    "model": result.usage.model,
                },
            )
            return {
                "report": enforced_report,
                "usage": [result.usage],
                "steps_executed": 1,
                "repair_attempts": attempt,
                "audit_trail": [event],
            }

    builder: StateGraph[ResearchState, None, ResearchState, ResearchState] = StateGraph(
        ResearchState
    )
    builder.add_node("router", router_node)
    builder.add_node("execute_tool", execute_tool_node, input_schema=ToolTaskState)
    builder.add_node("fallback_tool", fallback_tool_node)
    builder.add_node("fuse_evidence", fuse_evidence_node)
    builder.add_node("synthesize", synthesize_node)
    builder.add_node("validate_citations", validate_citations_node)
    builder.add_node("repair_report", repair_report_node)
    builder.add_node("plan_followup", plan_followup_node)

    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        fan_out_tools,
        ["execute_tool", "fuse_evidence"],
    )
    builder.add_edge("execute_tool", "fuse_evidence")
    builder.add_conditional_edges(
        "fuse_evidence",
        route_after_fusion,
        {"fallback_tool": "fallback_tool", "synthesize": "synthesize"},
    )
    builder.add_edge("fallback_tool", "fuse_evidence")
    builder.add_edge("synthesize", "validate_citations")
    builder.add_conditional_edges(
        "validate_citations",
        route_after_validation,
        {
            "repair_report": "repair_report",
            "plan_followup": "plan_followup",
            END: END,
        },
    )
    builder.add_edge("repair_report", "validate_citations")
    builder.add_conditional_edges(
        "plan_followup",
        fan_out_tools,
        ["execute_tool", "fuse_evidence"],
    )

    return builder.compile()


async def run_research(
    query: str,
    *,
    depth: ResearchDepth = "standard",
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    settings: Settings | None = None,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
    conversation_history: Sequence[ConversationTurn] = (),
    budget_guard: BudgetGuard | None = None,
    graph: CompiledStateGraph[ResearchState, None, Any, Any] | None = None,
    run_id: str | None = None,
    trace_id: str | None = None,
    metrics: MetricsRegistry | None = None,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
) -> ResearchRunResult:
    """Execute an end-to-end multi-source research run and return a typed auditable result."""
    active_settings = settings or get_settings()
    active_llm = llm or create_llm_client(active_settings)
    active_guard = budget_guard or BudgetGuard(
        max_steps=active_settings.max_agent_steps,
        max_tokens=active_settings.max_tokens_budget,
        max_tool_calls=active_settings.max_tools_per_query,
        max_rounds=active_settings.deep_research_max_rounds,
    )
    active_pricing = (
        pricing_overrides
        if pricing_overrides is not None
        else parse_model_pricing_json(active_settings.model_pricing_json)
    )

    owns_tools = graph is None and tools is None
    active_tools: Mapping[ToolName, ResearchTool] | None = tools
    if graph is not None:
        compiled_graph = graph
    else:
        if active_tools is None:
            active_tools = create_tool_registry(active_settings, llm=active_llm)
        compiled_graph = build_research_graph(
            llm=active_llm,
            tools=active_tools,
            max_tools_per_query=active_settings.max_tools_per_query,
            budget_guard=active_guard,
            tool_timeout_seconds=active_settings.tool_timeout_seconds,
            synthesis_max_tokens=active_settings.synthesis_max_tokens,
            max_deep_rounds=active_guard.max_rounds,
            enable_fallback=active_settings.router_fallback_enabled,
            metrics=metrics,
            pricing_overrides=active_pricing,
        )

    active_run_id = run_id or uuid.uuid4().hex[:12]
    active_trace_id = normalize_trace_id(trace_id)
    started = time.perf_counter()

    with start_node_span(
        "research.run",
        trace_id=active_trace_id,
        attributes={
            "era.run_id": active_run_id,
            "era.tenant_id": tenant_id,
            "era.depth": depth,
            "llm.provider": active_llm.provider,
            "llm.model": active_llm.model,
        },
    ) as root_span:
        active_trace_id = root_span.trace_id
        start_event = emit_audit_event(
            run_id=active_run_id,
            trace_id=active_trace_id,
            event_type="run_started",
            node="orchestrator",
            tenant_id=tenant_id,
            details={
                "depth": depth,
                "llm_provider": active_llm.provider,
                "llm_model": active_llm.model,
                "max_steps": active_guard.max_steps,
                "max_tool_calls": active_guard.max_tool_calls,
                "max_rounds": active_guard.max_rounds,
                "max_tokens": active_guard.max_tokens,
            },
        )

        initial_state: ResearchState = {
            "run_id": active_run_id,
            "trace_id": active_trace_id,
            "query": query,
            "depth": depth,
            "research_round": 1,
            "tenant_id": tenant_id,
            "conversation_id": conversation_id,
            "conversation_history": list(conversation_history),
            "plan": None,
            "active_plan": None,
            "raw_evidence": [],
            "fused_evidence": [],
            "report": None,
            "citation_validation": None,
            "usage": [],
            "errors": [],
            "steps_executed": 0,
            "tool_calls_executed": 0,
            "fallback_attempted": False,
            "repair_attempts": 0,
            "audit_trail": [start_event],
        }

        try:
            final_state = await compiled_graph.ainvoke(initial_state)
        except BudgetExceededError as exc:
            if metrics is not None:
                metrics.record_error(source="budget")
                metrics.record_run_completed(
                    status="error",
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                )
            emit_audit_event(
                run_id=active_run_id,
                trace_id=active_trace_id,
                event_type="budget_exceeded",
                node="orchestrator",
                tenant_id=tenant_id,
                duration_ms=(time.perf_counter() - started) * 1000.0,
                status="error",
                details={"reason": str(exc)},
            )
            raise
        finally:
            if owns_tools and active_tools is not None:
                close_tool_registry(active_tools)

        plan = final_state["plan"]
        report = final_state["report"]
        validation = final_state["citation_validation"]
        if plan is None or report is None or validation is None:
            raise RuntimeError("Research graph terminated without producing complete artifacts.")

        rounds_executed = max(1, final_state["research_round"])
        trailing_events: list[AuditEvent] = []
        if depth == "deep" and _has_actionable_limitations(report.limitations):
            affordable, stop_reason = active_guard.can_afford_next_round(
                current_round=rounds_executed,
                current_steps=final_state["steps_executed"],
                current_tool_calls=final_state["tool_calls_executed"],
                usage_entries=final_state["usage"],
            )
            if not affordable and stop_reason is not None:
                stop_status: AuditStatus = (
                    "ok" if stop_reason.startswith("max_rounds") else "warning"
                )
                trailing_events.append(
                    emit_audit_event(
                        run_id=active_run_id,
                        trace_id=active_trace_id,
                        event_type="deep_research_stopped",
                        node="orchestrator",
                        tenant_id=tenant_id,
                        status=stop_status,
                        details={
                            "round": rounds_executed,
                            "max_rounds": active_guard.max_rounds,
                            "reason": stop_reason,
                            "remaining_limitations": len(report.limitations),
                        },
                    )
                )

        total_duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        estimated_cost_usd = estimate_usage_cost_usd(
            final_state["usage"],
            pricing_overrides=active_pricing,
        )
        run_status: AuditStatus = (
            "ok" if validation.is_valid and not final_state["errors"] else "warning"
        )
        if metrics is not None:
            metrics.record_run_completed(status=run_status, duration_ms=total_duration_ms)

        end_event = emit_audit_event(
            run_id=active_run_id,
            trace_id=active_trace_id,
            event_type="run_completed",
            node="orchestrator",
            tenant_id=tenant_id,
            duration_ms=total_duration_ms,
            status=run_status,
            details={
                "depth": depth,
                "rounds_executed": rounds_executed,
                "steps_executed": final_state["steps_executed"],
                "tool_calls_executed": final_state["tool_calls_executed"],
                "repair_attempts": final_state["repair_attempts"],
                "total_tokens": sum(u.total_tokens for u in final_state["usage"]),
                "estimated_cost_usd": estimated_cost_usd,
                "error_count": len(final_state["errors"]),
            },
        )

        return ResearchRunResult(
            run_id=active_run_id,
            trace_id=active_trace_id,
            conversation_id=conversation_id,
            depth=depth,
            rounds_executed=rounds_executed,
            query=query,
            plan=plan,
            evidence=final_state["fused_evidence"],
            report=report,
            citation_validation=validation,
            usage=final_state["usage"],
            estimated_cost_usd=estimated_cost_usd,
            errors=final_state["errors"],
            steps_executed=final_state["steps_executed"],
            tool_calls_executed=final_state["tool_calls_executed"],
            repair_attempts=final_state["repair_attempts"],
            total_duration_ms=total_duration_ms,
            audit_trail=[*final_state["audit_trail"], *trailing_events, end_event],
        )


async def stream_research(
    query: str,
    *,
    depth: ResearchDepth = "standard",
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    settings: Settings | None = None,
    tenant_id: str | None = None,
    conversation_id: str | None = None,
    conversation_history: Sequence[ConversationTurn] = (),
    budget_guard: BudgetGuard | None = None,
    graph: CompiledStateGraph[ResearchState, None, Any, Any] | None = None,
    run_id: str | None = None,
    trace_id: str | None = None,
    metrics: MetricsRegistry | None = None,
    pricing_overrides: Mapping[str, PricingRates] | None = None,
    include_markdown: bool = True,
    include_audit_trail: bool = True,
    on_complete: Callable[[ResearchRunResult], Any] | None = None,
) -> AsyncIterator[ResearchStreamEvent]:
    """Stream graph progress events mirroring the AuditEvent contract via LangGraph astream."""
    active_settings = settings or get_settings()
    active_llm = llm or create_llm_client(active_settings)
    active_guard = budget_guard or BudgetGuard(
        max_steps=active_settings.max_agent_steps,
        max_tokens=active_settings.max_tokens_budget,
        max_tool_calls=active_settings.max_tools_per_query,
        max_rounds=active_settings.deep_research_max_rounds,
    )
    active_pricing = (
        pricing_overrides
        if pricing_overrides is not None
        else parse_model_pricing_json(active_settings.model_pricing_json)
    )

    owns_tools = graph is None and tools is None
    active_tools: Mapping[ToolName, ResearchTool] | None = tools
    if graph is not None:
        compiled_graph = graph
    else:
        if active_tools is None:
            active_tools = create_tool_registry(active_settings, llm=active_llm)
        compiled_graph = build_research_graph(
            llm=active_llm,
            tools=active_tools,
            max_tools_per_query=active_settings.max_tools_per_query,
            budget_guard=active_guard,
            tool_timeout_seconds=active_settings.tool_timeout_seconds,
            synthesis_max_tokens=active_settings.synthesis_max_tokens,
            max_deep_rounds=active_guard.max_rounds,
            enable_fallback=active_settings.router_fallback_enabled,
            metrics=metrics,
            pricing_overrides=active_pricing,
        )

    active_run_id = run_id or uuid.uuid4().hex[:12]
    active_trace_id = normalize_trace_id(trace_id)
    started = time.perf_counter()

    with start_node_span(
        "research.stream",
        trace_id=active_trace_id,
        attributes={
            "era.run_id": active_run_id,
            "era.tenant_id": tenant_id,
            "era.depth": depth,
            "llm.provider": active_llm.provider,
            "llm.model": active_llm.model,
        },
    ) as root_span:
        active_trace_id = root_span.trace_id
        start_event = emit_audit_event(
            run_id=active_run_id,
            trace_id=active_trace_id,
            event_type="run_started",
            node="orchestrator",
            tenant_id=tenant_id,
            details={
                "depth": depth,
                "llm_provider": active_llm.provider,
                "llm_model": active_llm.model,
                "max_steps": active_guard.max_steps,
                "max_tool_calls": active_guard.max_tool_calls,
                "max_rounds": active_guard.max_rounds,
                "max_tokens": active_guard.max_tokens,
            },
        )

        initial_state: ResearchState = {
            "run_id": active_run_id,
            "trace_id": active_trace_id,
            "query": query,
            "depth": depth,
            "research_round": 1,
            "tenant_id": tenant_id,
            "conversation_id": conversation_id,
            "conversation_history": list(conversation_history),
            "plan": None,
            "active_plan": None,
            "raw_evidence": [],
            "fused_evidence": [],
            "report": None,
            "citation_validation": None,
            "usage": [],
            "errors": [],
            "steps_executed": 0,
            "tool_calls_executed": 0,
            "fallback_attempted": False,
            "repair_attempts": 0,
            "audit_trail": [start_event],
        }

        plan: ResearchPlan | None = None
        active_plan: ResearchPlan | None = None
        research_round = 1
        fused_evidence: list[Evidence] = []
        report: ResearchReport | None = None
        validation: CitationValidationResult | None = None
        usage: list[LLMUsage] = []
        errors: list[str] = []
        steps_executed = 0
        tool_calls_executed = 0
        repair_attempts = 0
        audit_trail: list[AuditEvent] = [start_event]

        try:
            yield _stream_event_from_audit(start_event, event_type="run_started")

            async for chunk in compiled_graph.astream(initial_state, stream_mode="updates"):
                if not isinstance(chunk, Mapping):
                    continue
                for node_name, update in chunk.items():
                    if not isinstance(update, Mapping):
                        continue

                    if "plan" in update and isinstance(update["plan"], ResearchPlan):
                        plan = update["plan"]
                    if "active_plan" in update and isinstance(update["active_plan"], ResearchPlan):
                        active_plan = update["active_plan"]
                    if "research_round" in update and isinstance(update["research_round"], int):
                        research_round = max(1, update["research_round"])
                    if "fused_evidence" in update and isinstance(update["fused_evidence"], list):
                        fused_evidence = list(update["fused_evidence"])
                    if "report" in update and isinstance(update["report"], ResearchReport):
                        report = update["report"]
                    if "citation_validation" in update and isinstance(
                        update["citation_validation"], CitationValidationResult
                    ):
                        validation = update["citation_validation"]
                    if "usage" in update and isinstance(update["usage"], list):
                        usage.extend(update["usage"])
                    if "errors" in update and isinstance(update["errors"], list):
                        errors.extend(update["errors"])
                    if "steps_executed" in update and isinstance(update["steps_executed"], int):
                        steps_executed += update["steps_executed"]
                    if "tool_calls_executed" in update and isinstance(
                        update["tool_calls_executed"], int
                    ):
                        tool_calls_executed += update["tool_calls_executed"]
                    if "repair_attempts" in update and isinstance(update["repair_attempts"], int):
                        repair_attempts = update["repair_attempts"]

                    node_audits = update.get("audit_trail")
                    if not isinstance(node_audits, list):
                        continue
                    for audit in node_audits:
                        if not isinstance(audit, AuditEvent):
                            continue
                        audit_trail.append(audit)

                        if node_name == "router" and plan is not None:
                            yield _stream_event_from_audit(
                                audit,
                                event_type="router_planned",
                                data={"plan": plan.model_dump(mode="json")},
                            )
                        elif node_name == "plan_followup" and plan is not None:
                            round_plan = active_plan or plan
                            yield _stream_event_from_audit(
                                audit,
                                event_type="deep_round_planned",
                                data={
                                    "plan": round_plan.model_dump(mode="json"),
                                    "merged_plan": plan.model_dump(mode="json"),
                                    "round": research_round,
                                },
                            )
                        elif node_name == "execute_tool":
                            tool_event_type: StreamEventType = (
                                "tool_failed"
                                if audit.event_type == "tool_failed"
                                else "tool_executed"
                            )
                            yield _stream_event_from_audit(
                                audit,
                                event_type=tool_event_type,
                                data=dict(audit.details),
                            )
                        elif node_name == "fallback_tool":
                            yield _stream_event_from_audit(
                                audit,
                                event_type="tool_fallback_triggered",
                                data=dict(audit.details),
                            )
                        elif node_name == "fuse_evidence":
                            yield _stream_event_from_audit(
                                audit,
                                event_type="evidence_fused",
                                data={
                                    "evidence": [
                                        ev.model_dump(mode="json") for ev in fused_evidence
                                    ]
                                },
                            )
                        elif node_name == "synthesize" and report is not None:
                            yield _stream_event_from_audit(
                                audit,
                                event_type="report_ready",
                                data={"report": report.model_dump(mode="json")},
                            )
                        elif node_name == "repair_report" and report is not None:
                            yield _stream_event_from_audit(
                                audit,
                                event_type="report_repaired",
                                data={
                                    "report": report.model_dump(mode="json"),
                                    "attempt": repair_attempts,
                                },
                            )
                        elif node_name == "validate_citations" and validation is not None:
                            yield _stream_event_from_audit(
                                audit,
                                event_type="citations_validated",
                                data={"citation_validation": validation.model_dump(mode="json")},
                            )

            if plan is None or report is None or validation is None:
                raise RuntimeError(
                    "Research graph terminated without producing complete artifacts."
                )

            if depth == "deep" and _has_actionable_limitations(report.limitations):
                affordable, stop_reason = active_guard.can_afford_next_round(
                    current_round=research_round,
                    current_steps=steps_executed,
                    current_tool_calls=tool_calls_executed,
                    usage_entries=usage,
                )
                if not affordable and stop_reason is not None:
                    stop_status: AuditStatus = (
                        "ok" if stop_reason.startswith("max_rounds") else "warning"
                    )
                    stop_event = emit_audit_event(
                        run_id=active_run_id,
                        trace_id=active_trace_id,
                        event_type="deep_research_stopped",
                        node="orchestrator",
                        tenant_id=tenant_id,
                        status=stop_status,
                        details={
                            "round": research_round,
                            "max_rounds": active_guard.max_rounds,
                            "reason": stop_reason,
                            "remaining_limitations": len(report.limitations),
                        },
                    )
                    audit_trail.append(stop_event)
                    yield _stream_event_from_audit(
                        stop_event,
                        event_type="deep_research_stopped",
                        data=dict(stop_event.details),
                    )

            total_duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            estimated_cost_usd = estimate_usage_cost_usd(
                usage,
                pricing_overrides=active_pricing,
            )
            run_status: AuditStatus = "ok" if validation.is_valid and not errors else "warning"
            if metrics is not None:
                metrics.record_run_completed(status=run_status, duration_ms=total_duration_ms)

            end_event = emit_audit_event(
                run_id=active_run_id,
                trace_id=active_trace_id,
                event_type="run_completed",
                node="orchestrator",
                tenant_id=tenant_id,
                duration_ms=total_duration_ms,
                status=run_status,
                details={
                    "depth": depth,
                    "rounds_executed": research_round,
                    "steps_executed": steps_executed,
                    "tool_calls_executed": tool_calls_executed,
                    "repair_attempts": repair_attempts,
                    "total_tokens": sum(u.total_tokens for u in usage),
                    "estimated_cost_usd": estimated_cost_usd,
                    "error_count": len(errors),
                },
            )
            audit_trail.append(end_event)

            result = ResearchRunResult(
                run_id=active_run_id,
                trace_id=active_trace_id,
                conversation_id=conversation_id,
                depth=depth,
                rounds_executed=research_round,
                query=query,
                plan=plan,
                evidence=fused_evidence,
                report=report,
                citation_validation=validation,
                usage=usage,
                estimated_cost_usd=estimated_cost_usd,
                errors=errors,
                steps_executed=steps_executed,
                tool_calls_executed=tool_calls_executed,
                repair_attempts=repair_attempts,
                total_duration_ms=total_duration_ms,
                audit_trail=audit_trail,
            )
            if on_complete is not None:
                on_complete(result)

            result_payload: dict[str, Any] = {
                "run_id": result.run_id,
                "trace_id": result.trace_id,
                "conversation_id": result.conversation_id,
                "depth": result.depth,
                "rounds_executed": result.rounds_executed,
                "query": result.query,
                "plan": result.plan.model_dump(mode="json"),
                "evidence": [ev.model_dump(mode="json") for ev in result.evidence],
                "report": result.report.model_dump(mode="json"),
                "citation_validation": result.citation_validation.model_dump(mode="json"),
                "total_tokens": result.total_tokens,
                "estimated_cost_usd": result.estimated_cost_usd,
                "steps_executed": result.steps_executed,
                "tool_calls_executed": result.tool_calls_executed,
                "total_duration_ms": result.total_duration_ms,
                "errors": list(result.errors),
                "markdown": result.to_markdown() if include_markdown else None,
                "audit_trail": (
                    [ev.model_dump(mode="json") for ev in result.audit_trail]
                    if include_audit_trail
                    else []
                ),
            }
            yield _stream_event_from_audit(
                end_event,
                event_type="run_completed",
                data={"result": result_payload},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            code, safe_message = _classify_stream_error(exc)
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            if metrics is not None:
                metrics.record_error(
                    source="budget" if isinstance(exc, BudgetExceededError) else "graph"
                )
                metrics.record_run_completed(status="error", duration_ms=elapsed_ms)
            err_audit = emit_audit_event(
                run_id=active_run_id,
                trace_id=active_trace_id,
                event_type="budget_exceeded"
                if isinstance(exc, BudgetExceededError)
                else "api_error",
                node="orchestrator",
                tenant_id=tenant_id,
                duration_ms=elapsed_ms,
                status="error",
                details={
                    "code": code,
                    "exception_type": type(exc).__name__,
                    "error": str(exc),
                },
            )
            yield ResearchStreamEvent(
                event_id=err_audit.event_id,
                run_id=active_run_id,
                trace_id=active_trace_id,
                timestamp=err_audit.timestamp,
                event_type="error",
                node="orchestrator",
                tenant_id=tenant_id,
                duration_ms=err_audit.duration_ms,
                status="error",
                details={"code": code, "message": safe_message},
                data={
                    "error": {
                        "code": code,
                        "message": safe_message,
                        "run_id": active_run_id,
                    }
                },
            )
        finally:
            if owns_tools and active_tools is not None:
                close_tool_registry(active_tools)
