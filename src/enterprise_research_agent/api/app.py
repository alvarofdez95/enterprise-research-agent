"""FastAPI application exposing research execution, health checks, and graph topology."""

from collections.abc import Mapping

from fastapi import FastAPI, HTTPException, status

from enterprise_research_agent import __version__
from enterprise_research_agent.api.schemas import (
    GraphStructureResponse,
    HealthResponse,
    ResearchRequest,
    ResearchResponse,
)
from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.graph.builder import build_research_graph, run_research
from enterprise_research_agent.llm.mock import MockLLM
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.schemas.research import ToolName
from enterprise_research_agent.security.budget_guard import BudgetExceededError, BudgetGuard
from enterprise_research_agent.tools.protocol import ResearchTool


def create_app(
    *,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    budget_guard: BudgetGuard | None = None,
) -> FastAPI:
    """Create the FastAPI application without eagerly loading environment secrets at import time."""
    application = FastAPI(
        title="Enterprise Research Agent API",
        version=__version__,
        description=(
            "Multi-source enterprise research agent with parallel LangGraph orchestration, "
            "verifiable citations, tenant isolation, and structured audit trails."
        ),
    )

    def _active_settings() -> Settings:
        return settings or get_settings()

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        active = _active_settings()
        return HealthResponse(
            status="ok",
            version=__version__,
            config=active.public_summary(),
        )

    @application.get("/graph", response_model=GraphStructureResponse, tags=["system"])
    async def graph_topology() -> GraphStructureResponse:
        compiled = build_research_graph(llm=MockLLM(), tools={})
        drawable = compiled.get_graph()
        nodes = sorted(drawable.nodes.keys())
        edges = sorted((edge.source, edge.target) for edge in drawable.edges)
        return GraphStructureResponse(
            nodes=nodes,
            edges=edges,
            mermaid=drawable.draw_mermaid(),
        )

    @application.post("/research", response_model=ResearchResponse, tags=["research"])
    async def research(payload: ResearchRequest) -> ResearchResponse:
        active = _active_settings()
        try:
            result = await run_research(
                payload.query,
                llm=llm,
                tools=tools,
                settings=active,
                tenant_id=payload.tenant_id,
                budget_guard=budget_guard,
            )
        except BudgetExceededError as exc:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=str(exc),
            ) from exc

        return ResearchResponse(
            run_id=result.run_id,
            query=result.query,
            plan=result.plan,
            evidence=result.evidence,
            report=result.report,
            citation_validation=result.citation_validation,
            total_tokens=result.total_tokens,
            steps_executed=result.steps_executed,
            total_duration_ms=result.total_duration_ms,
            errors=result.errors,
            markdown=result.to_markdown() if payload.include_markdown else None,
            audit_trail=result.audit_trail if payload.include_audit_trail else [],
        )

    return application


app = create_app()
