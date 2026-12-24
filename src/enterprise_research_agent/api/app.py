"""FastAPI application exposing research execution, health checks, and graph topology."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from langgraph.graph.state import CompiledStateGraph

from enterprise_research_agent import __version__
from enterprise_research_agent.api.auth import (
    AuthenticationError,
    AuthorizationError,
    AuthPrincipal,
    AuthService,
    resolve_effective_tenant,
)
from enterprise_research_agent.api.middleware import (
    BodySizeLimitMiddleware,
    LazyCORSMiddleware,
    SecurityHeadersMiddleware,
    TenantRateLimiter,
)
from enterprise_research_agent.api.schemas import (
    GraphStructureResponse,
    HealthResponse,
    ResearchRequest,
    ResearchResponse,
)
from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.graph.builder import build_research_graph, run_research
from enterprise_research_agent.graph.state import ResearchState
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.observability.audit import emit_audit_event
from enterprise_research_agent.schemas.research import ToolName
from enterprise_research_agent.security.budget_guard import BudgetExceededError, BudgetGuard
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.registry import close_tool_registry, create_tool_registry


@dataclass(slots=True)
class _AppRuntime:
    """Cached application-scoped dependencies initialized once per app lifecycle."""

    settings: Settings
    llm: LLMClient
    tools: Mapping[ToolName, ResearchTool]
    budget_guard: BudgetGuard
    auth_service: AuthService
    rate_limiter: TenantRateLimiter
    graph: CompiledStateGraph[ResearchState, None, Any, Any]
    graph_topology: GraphStructureResponse
    owns_tools: bool


def _compute_graph_topology(
    compiled: CompiledStateGraph[ResearchState, None, Any, Any],
) -> GraphStructureResponse:
    """Extract sorted nodes, edges, and Mermaid representation from a compiled graph."""
    drawable = compiled.get_graph()
    nodes = sorted(drawable.nodes.keys())
    edges = sorted((edge.source, edge.target) for edge in drawable.edges)
    return GraphStructureResponse(
        nodes=nodes,
        edges=edges,
        mermaid=drawable.draw_mermaid(),
    )


def create_app(
    *,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    budget_guard: BudgetGuard | None = None,
    auth_service: AuthService | None = None,
    rate_limiter: TenantRateLimiter | None = None,
) -> FastAPI:
    """Create the FastAPI application without eagerly loading environment secrets at import time."""
    init_lock = asyncio.Lock()

    async def _ensure_runtime(application: FastAPI) -> _AppRuntime:
        existing = getattr(application.state, "runtime", None)
        if isinstance(existing, _AppRuntime):
            return existing

        async with init_lock:
            existing = getattr(application.state, "runtime", None)
            if isinstance(existing, _AppRuntime):
                return existing

            active_settings = settings or get_settings()
            active_llm = llm or create_llm_client(active_settings)
            owns_tools = tools is None
            active_tools = tools if tools is not None else create_tool_registry(active_settings)
            active_guard = budget_guard or BudgetGuard(
                max_steps=active_settings.max_agent_steps,
                max_tokens=active_settings.max_tokens_budget,
            )
            active_auth = auth_service or AuthService.from_settings(active_settings)
            active_limiter = rate_limiter or TenantRateLimiter(
                max_requests=active_settings.rate_limit_requests_per_window,
                window_seconds=active_settings.rate_limit_window_seconds,
            )
            compiled_graph = build_research_graph(
                llm=active_llm,
                tools=active_tools,
                max_tools_per_query=active_settings.max_tools_per_query,
                budget_guard=active_guard,
            )
            runtime = _AppRuntime(
                settings=active_settings,
                llm=active_llm,
                tools=active_tools,
                budget_guard=active_guard,
                auth_service=active_auth,
                rate_limiter=active_limiter,
                graph=compiled_graph,
                graph_topology=_compute_graph_topology(compiled_graph),
                owns_tools=owns_tools,
            )
            application.state.runtime = runtime
            application.state.settings = active_settings
            application.state.llm = active_llm
            application.state.tools = active_tools
            application.state.budget_guard = active_guard
            application.state.auth_service = active_auth
            application.state.rate_limiter = active_limiter
            application.state.graph = compiled_graph
            return runtime

    async def _check_pgvector_populated(runtime: _AppRuntime) -> None:
        if runtime.settings.retriever_backend != "pgvector":
            return
        rag_tool = runtime.tools.get("rag")
        if not isinstance(rag_tool, RAGResearchTool):
            return
        try:
            chunk_count = await rag_tool.retriever.count_chunks()
        except Exception as exc:
            emit_audit_event(
                run_id="startup",
                event_type="rag_store_empty",
                node="api_startup",
                status="warning",
                details={
                    "retriever_backend": "pgvector",
                    "chunk_count": 0,
                    "error": str(exc),
                    "hint": "Run 'enterprise-research-ingest --documents-dir data/documents'.",
                },
            )
            return

        if chunk_count == 0:
            emit_audit_event(
                run_id="startup",
                event_type="rag_store_empty",
                node="api_startup",
                status="warning",
                details={
                    "retriever_backend": "pgvector",
                    "chunk_count": 0,
                    "hint": "Run 'enterprise-research-ingest --documents-dir data/documents'.",
                },
            )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime = await _ensure_runtime(application)
        await _check_pgvector_populated(runtime)
        try:
            yield
        finally:
            if runtime.owns_tools:
                close_tool_registry(runtime.tools)
            for attr in (
                "runtime",
                "settings",
                "llm",
                "tools",
                "budget_guard",
                "auth_service",
                "rate_limiter",
                "graph",
            ):
                if hasattr(application.state, attr):
                    delattr(application.state, attr)

    application = FastAPI(
        title="Enterprise Research Agent API",
        version=__version__,
        description=(
            "Multi-source enterprise research agent with parallel LangGraph orchestration, "
            "verifiable citations, tenant isolation, and structured audit trails."
        ),
        lifespan=lifespan,
    )

    def _active_settings() -> Settings:
        cached = getattr(application.state, "settings", None)
        if isinstance(cached, Settings):
            return cached
        return settings or get_settings()

    # Middleware order (last added = outermost): SecurityHeaders -> CORS -> BodySizeLimit -> routes
    application.add_middleware(BodySizeLimitMiddleware, settings_provider=_active_settings)
    application.add_middleware(LazyCORSMiddleware, settings_provider=_active_settings)
    application.add_middleware(SecurityHeadersMiddleware)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        active = _active_settings()
        return HealthResponse(
            status="ok",
            version=__version__,
            config=active.public_summary(),
        )

    async def _require_principal(
        authorization: Annotated[str | None, Header()] = None,
    ) -> AuthPrincipal:
        runtime = await _ensure_runtime(application)
        try:
            return runtime.auth_service.authenticate_header(authorization)
        except AuthenticationError as exc:
            emit_audit_event(
                run_id="auth",
                event_type="auth_denied",
                node="api_auth",
                status="warning",
                details={"reason": str(exc)},
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

    @application.get("/graph", response_model=GraphStructureResponse, tags=["system"])
    async def graph_topology() -> GraphStructureResponse:
        runtime = await _ensure_runtime(application)
        return runtime.graph_topology

    @application.post("/research", response_model=ResearchResponse, tags=["research"])
    async def research(
        payload: ResearchRequest,
        response: Response,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> ResearchResponse:
        runtime = await _ensure_runtime(application)
        try:
            effective_tenant_id = resolve_effective_tenant(principal, payload.tenant_id)
        except AuthorizationError as exc:
            emit_audit_event(
                run_id="auth",
                event_type="auth_denied",
                node="api_auth",
                tenant_id=principal.tenant_id,
                status="warning",
                details={
                    "subject": principal.subject,
                    "role": principal.role,
                    "requested_tenant_id": payload.tenant_id,
                    "reason": str(exc),
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

        rate_limit_key = (
            f"tenant:{effective_tenant_id}"
            if effective_tenant_id is not None
            else f"subject:{principal.subject}"
        )
        decision = runtime.rate_limiter.check_and_record(rate_limit_key)
        if not decision.allowed:
            emit_audit_event(
                run_id="rate_limit",
                event_type="rate_limit_exceeded",
                node="api_rate_limit",
                tenant_id=effective_tenant_id,
                status="warning",
                details={
                    "subject": principal.subject,
                    "limit": decision.limit,
                    "retry_after_seconds": decision.reset_after_seconds,
                },
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Rate limit exceeded ({decision.limit} requests per window). "
                    f"Retry after {decision.reset_after_seconds}s."
                ),
                headers=decision.response_headers(),
            )
        for header_name, header_val in decision.response_headers().items():
            response.headers[header_name] = header_val

        try:
            result = await run_research(
                payload.query,
                llm=runtime.llm,
                tools=runtime.tools,
                settings=runtime.settings,
                tenant_id=effective_tenant_id,
                budget_guard=runtime.budget_guard,
                graph=runtime.graph,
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
