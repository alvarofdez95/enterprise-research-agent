"""LangGraph StateGraph assembly and high-level async runner for enterprise research."""

from collections.abc import Mapping
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Send
from pydantic import BaseModel, Field

from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.graph.state import ResearchState, ToolTaskState
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.prompts.research import (
    build_router_messages,
    build_synthesis_messages,
)
from enterprise_research_agent.schemas.llm import LLMUsage
from enterprise_research_agent.schemas.research import (
    Evidence,
    ResearchPlan,
    ResearchReport,
    ToolName,
)
from enterprise_research_agent.services.citations import (
    CitationValidationResult,
    validate_citations,
)
from enterprise_research_agent.services.evidence import fuse_evidence
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.registry import create_tool_registry


class ResearchRunResult(BaseModel):
    """Typed result returned after executing the full research graph."""

    query: str
    plan: ResearchPlan
    evidence: list[Evidence] = Field(default_factory=list)
    report: ResearchReport
    citation_validation: CitationValidationResult
    usage: list[LLMUsage] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    steps_executed: int = Field(default=0, ge=0)

    @property
    def total_tokens(self) -> int:
        """Aggregate token usage across all LLM steps."""
        return sum(entry.total_tokens for entry in self.usage)

    def to_markdown(self) -> str:
        """Render the final report with resolved evidence sources."""
        evidence_map = {item.evidence_id: item for item in self.evidence}
        return self.report.to_markdown(evidence_map=evidence_map)


def build_research_graph(
    *,
    llm: LLMClient,
    tools: Mapping[ToolName, ResearchTool],
    max_tools_per_query: int = 4,
) -> CompiledStateGraph[ResearchState, None, Any, Any]:
    """Compile the multi-source research StateGraph with parallel tool fan-out."""

    async def router_node(state: ResearchState) -> dict[str, Any]:
        messages = build_router_messages(state["query"])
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
                reasoning=plan.reasoning,
            )

        return {
            "plan": plan,
            "usage": [result.usage],
            "steps_executed": 1,
        }

    def fan_out_tools(state: ResearchState) -> list[Send] | str:
        plan = state["plan"]
        if plan is None or not plan.tools:
            return "fuse_evidence"

        return [
            Send(
                "execute_tool",
                ToolTaskState(
                    tool_name=tool_name,
                    sub_query=plan.sub_queries.get(tool_name, state["query"]),
                    tenant_id=state["tenant_id"],
                ),
            )
            for tool_name in plan.tools
        ]

    async def execute_tool_node(state: ToolTaskState) -> dict[str, Any]:
        tool_name = state["tool_name"]
        tool = tools.get(tool_name)
        if tool is None:
            return {
                "errors": [f"Tool '{tool_name}' is not registered."],
                "steps_executed": 1,
            }

        try:
            items = await tool.run(state["sub_query"], tenant_id=state["tenant_id"])
        except Exception as exc:
            return {
                "errors": [f"Tool '{tool_name}' failed: {exc}"],
                "steps_executed": 1,
            }

        return {
            "raw_evidence": items,
            "steps_executed": 1,
        }

    def fuse_evidence_node(state: ResearchState) -> dict[str, Any]:
        fused = fuse_evidence(state["raw_evidence"])
        return {
            "fused_evidence": fused,
            "steps_executed": 1,
        }

    async def synthesize_node(state: ResearchState) -> dict[str, Any]:
        messages = build_synthesis_messages(
            state["query"],
            state["fused_evidence"],
            errors=state["errors"],
        )
        result = await llm.generate_structured(messages, ResearchReport)
        return {
            "report": result.parsed,
            "usage": [result.usage],
            "steps_executed": 1,
        }

    def validate_citations_node(state: ResearchState) -> dict[str, Any]:
        report = state["report"]
        if report is None:
            raise RuntimeError("ResearchReport missing before citation validation.")
        validation = validate_citations(report, state["fused_evidence"])
        return {
            "citation_validation": validation,
            "steps_executed": 1,
        }

    builder: StateGraph[ResearchState, None, ResearchState, ResearchState] = StateGraph(
        ResearchState
    )
    builder.add_node("router", router_node)
    builder.add_node("execute_tool", execute_tool_node, input_schema=ToolTaskState)
    builder.add_node("fuse_evidence", fuse_evidence_node)
    builder.add_node("synthesize", synthesize_node)
    builder.add_node("validate_citations", validate_citations_node)

    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        fan_out_tools,
        ["execute_tool", "fuse_evidence"],
    )
    builder.add_edge("execute_tool", "fuse_evidence")
    builder.add_edge("fuse_evidence", "synthesize")
    builder.add_edge("synthesize", "validate_citations")
    builder.add_edge("validate_citations", END)

    return builder.compile()


async def run_research(
    query: str,
    *,
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    settings: Settings | None = None,
    tenant_id: str | None = None,
) -> ResearchRunResult:
    """Execute an end-to-end multi-source research run and return a typed result."""
    active_settings = settings or get_settings()
    active_llm = llm or create_llm_client(active_settings)
    active_tools = tools if tools is not None else create_tool_registry(active_settings)

    graph = build_research_graph(
        llm=active_llm,
        tools=active_tools,
        max_tools_per_query=active_settings.max_tools_per_query,
    )

    initial_state: ResearchState = {
        "query": query,
        "tenant_id": tenant_id,
        "plan": None,
        "raw_evidence": [],
        "fused_evidence": [],
        "report": None,
        "citation_validation": None,
        "usage": [],
        "errors": [],
        "steps_executed": 0,
    }
    final_state = await graph.ainvoke(initial_state)

    plan = final_state["plan"]
    report = final_state["report"]
    validation = final_state["citation_validation"]
    if plan is None or report is None or validation is None:
        raise RuntimeError("Research graph terminated without producing complete artifacts.")

    return ResearchRunResult(
        query=query,
        plan=plan,
        evidence=final_state["fused_evidence"],
        report=report,
        citation_validation=validation,
        usage=final_state["usage"],
        errors=final_state["errors"],
        steps_executed=final_state["steps_executed"],
    )
