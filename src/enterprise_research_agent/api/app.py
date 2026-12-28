"""FastAPI application exposing research execution, health checks, and graph topology."""

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any

import httpx
from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse
from langgraph.graph.state import CompiledStateGraph
from starlette.exceptions import HTTPException as StarletteHTTPException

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
    RequestIDMiddleware,
    SecurityHeadersMiddleware,
    TenantRateLimiter,
    UnhandledErrorMiddleware,
    build_error_response,
)
from enterprise_research_agent.api.schemas import (
    AdminConfigResponse,
    DocumentDeleteResponse,
    DocumentIngestionJob,
    DocumentListResponse,
    GDPRErasureRequest,
    GDPRErasureResponse,
    GraphStructureResponse,
    HealthResponse,
    PaginatedRunsResponse,
    ReadinessCheck,
    ReadinessResponse,
    ResearchRequest,
    ResearchResponse,
    RunAuditResponse,
    RunDeleteResponse,
    RunDetailResponse,
)
from enterprise_research_agent.config import Settings, get_settings
from enterprise_research_agent.graph.builder import (
    build_research_graph,
    run_research,
    stream_research,
)
from enterprise_research_agent.graph.state import ResearchState
from enterprise_research_agent.llm.errors import LLMError, LLMTimeoutError
from enterprise_research_agent.llm.factory import create_llm_client
from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.observability.audit import emit_audit_event, set_audit_sink
from enterprise_research_agent.observability.metrics import (
    PROMETHEUS_CONTENT_TYPE,
    MetricsRegistry,
)
from enterprise_research_agent.observability.pricing import PricingRates, parse_model_pricing_json
from enterprise_research_agent.observability.sink import AuditSink, create_audit_sink
from enterprise_research_agent.observability.tracing import (
    configure_tracing,
    normalize_trace_id,
    parse_traceparent_header,
)
from enterprise_research_agent.rag.ingestion import (
    DocumentTooLargeError,
    UnsupportedDocumentTypeError,
    parse_uploaded_document,
)
from enterprise_research_agent.rag.models import Document
from enterprise_research_agent.schemas.research import ToolName
from enterprise_research_agent.security.budget_guard import BudgetExceededError, BudgetGuard
from enterprise_research_agent.security.mcp_policy import MCPPolicyViolation
from enterprise_research_agent.security.sql_guard import SQLPolicyViolation
from enterprise_research_agent.storage.conversations import (
    ConversationStore,
    ConversationTurn,
    InMemoryConversationStore,
)
from enterprise_research_agent.storage.runs import (
    ExportFormat,
    RunStore,
    create_run_store,
    render_run_pdf,
)
from enterprise_research_agent.tools.mcp import MCPResearchTool
from enterprise_research_agent.tools.protocol import ResearchTool
from enterprise_research_agent.tools.rag import RAGResearchTool
from enterprise_research_agent.tools.registry import close_tool_registry, create_tool_registry
from enterprise_research_agent.tools.sql import SafeSQLTool

_HTTP_STATUS_CODES: dict[int, str] = {
    400: "bad_request",
    401: "authentication_failed",
    403: "authorization_denied",
    404: "not_found",
    405: "method_not_allowed",
    413: "request_too_large",
    415: "unsupported_media_type",
    422: "validation_error",
    429: "rate_limit_exceeded",
    503: "service_unavailable",
}


def _request_run_id(request: Request) -> str:
    candidate = getattr(request.state, "request_id", None)
    if isinstance(candidate, str) and candidate:
        return candidate
    return uuid.uuid4().hex[:12]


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
    run_store: RunStore
    conversation_store: ConversationStore
    metrics: MetricsRegistry
    pricing_overrides: dict[str, PricingRates]
    audit_sink: AuditSink | None
    owns_tools: bool
    owns_run_store: bool
    owns_audit_sink: bool
    document_jobs: dict[str, DocumentIngestionJob] = field(default_factory=dict)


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


def _register_exception_handlers(application: FastAPI) -> None:
    """Attach global handlers producing uniform {error: {code, message, run_id}} payloads."""

    @application.exception_handler(BudgetExceededError)
    async def handle_budget_exceeded(request: Request, exc: BudgetExceededError) -> Response:
        return build_error_response(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            code="budget_exceeded",
            message=str(exc),
            run_id=_request_run_id(request),
        )

    @application.exception_handler(LLMTimeoutError)
    @application.exception_handler(TimeoutError)
    @application.exception_handler(httpx.TimeoutException)
    async def handle_llm_timeout(request: Request, exc: Exception) -> Response:
        run_id = _request_run_id(request)
        emit_audit_event(
            run_id=run_id,
            event_type="api_error",
            node="api_error_handler",
            status="error",
            details={
                "code": "llm_timeout",
                "exception_type": type(exc).__name__,
                "error": str(exc),
            },
        )
        return build_error_response(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            code="llm_timeout",
            message="Upstream LLM provider timed out.",
            run_id=run_id,
        )

    @application.exception_handler(LLMError)
    async def handle_llm_error(request: Request, exc: LLMError) -> Response:
        run_id = _request_run_id(request)
        emit_audit_event(
            run_id=run_id,
            event_type="api_error",
            node="api_error_handler",
            status="error",
            details={
                "code": "llm_provider_error",
                "exception_type": type(exc).__name__,
                "error": str(exc),
            },
        )
        return build_error_response(
            status_code=status.HTTP_502_BAD_GATEWAY,
            code="llm_provider_error",
            message="Upstream LLM provider error.",
            run_id=run_id,
        )

    @application.exception_handler(MCPPolicyViolation)
    async def handle_mcp_policy_violation(request: Request, exc: MCPPolicyViolation) -> Response:
        run_id = _request_run_id(request)
        emit_audit_event(
            run_id=run_id,
            event_type="api_error",
            node="api_error_handler",
            status="warning",
            details={"code": "mcp_policy_violation", "error": str(exc)},
        )
        return build_error_response(
            status_code=status.HTTP_403_FORBIDDEN,
            code="mcp_policy_violation",
            message=str(exc),
            run_id=run_id,
        )

    @application.exception_handler(SQLPolicyViolation)
    async def handle_sql_policy_violation(request: Request, exc: SQLPolicyViolation) -> Response:
        run_id = _request_run_id(request)
        emit_audit_event(
            run_id=run_id,
            event_type="api_error",
            node="api_error_handler",
            status="warning",
            details={"code": "sql_policy_violation", "error": str(exc)},
        )
        return build_error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="sql_policy_violation",
            message=str(exc),
            run_id=run_id,
        )

    @application.exception_handler(RequestValidationError)
    async def handle_request_validation(request: Request, exc: RequestValidationError) -> Response:
        parts: list[str] = []
        for err in exc.errors():
            loc = ".".join(str(segment) for segment in err.get("loc", ()) if segment != "body")
            msg = str(err.get("msg", "Invalid value"))
            parts.append(f"{loc}: {msg}" if loc else msg)
        summary = "; ".join(parts) if parts else "Request payload validation failed."
        return build_error_response(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            code="validation_error",
            message=summary,
            run_id=_request_run_id(request),
        )

    @application.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
        detail: Any = exc.detail
        if isinstance(detail, dict) and "code" in detail and "message" in detail:
            code = str(detail["code"])
            message = str(detail["message"])
        else:
            code = _HTTP_STATUS_CODES.get(exc.status_code, "http_error")
            message = str(detail) if detail else "HTTP request failed."
        headers = dict(exc.headers) if exc.headers else None
        return build_error_response(
            status_code=exc.status_code,
            code=code,
            message=message,
            run_id=_request_run_id(request),
            headers=headers,
        )


def create_app(
    *,
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    tools: Mapping[ToolName, ResearchTool] | None = None,
    budget_guard: BudgetGuard | None = None,
    auth_service: AuthService | None = None,
    rate_limiter: TenantRateLimiter | None = None,
    run_store: RunStore | None = None,
    conversation_store: ConversationStore | None = None,
    metrics: MetricsRegistry | None = None,
    audit_sink: AuditSink | None = None,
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
            active_tools = (
                tools
                if tools is not None
                else create_tool_registry(active_settings, llm=active_llm)
            )
            active_guard = budget_guard or BudgetGuard(
                max_steps=active_settings.max_agent_steps,
                max_tokens=active_settings.max_tokens_budget,
                max_tool_calls=active_settings.max_tools_per_query,
                max_rounds=active_settings.deep_research_max_rounds,
            )
            active_auth = auth_service or AuthService.from_settings(active_settings)
            active_limiter = rate_limiter or TenantRateLimiter(
                max_requests=active_settings.rate_limit_requests_per_window,
                window_seconds=active_settings.rate_limit_window_seconds,
            )
            owns_run_store = run_store is None
            active_run_store = (
                run_store if run_store is not None else create_run_store(active_settings)
            )
            active_conversation_store: ConversationStore = (
                conversation_store
                if conversation_store is not None
                else InMemoryConversationStore()
            )
            active_metrics = metrics if metrics is not None else MetricsRegistry()
            active_pricing = parse_model_pricing_json(active_settings.model_pricing_json)
            owns_audit_sink = audit_sink is None
            active_audit_sink = (
                audit_sink if audit_sink is not None else create_audit_sink(active_settings)
            )
            configure_tracing(active_settings)
            if active_audit_sink is not None:
                set_audit_sink(active_audit_sink)

            compiled_graph = build_research_graph(
                llm=active_llm,
                tools=active_tools,
                max_tools_per_query=active_settings.max_tools_per_query,
                budget_guard=active_guard,
                tool_timeout_seconds=active_settings.tool_timeout_seconds,
                synthesis_max_tokens=active_settings.synthesis_max_tokens,
                max_deep_rounds=active_guard.max_rounds,
                enable_fallback=active_settings.router_fallback_enabled,
                metrics=active_metrics,
                pricing_overrides=active_pricing,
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
                run_store=active_run_store,
                conversation_store=active_conversation_store,
                metrics=active_metrics,
                pricing_overrides=active_pricing,
                audit_sink=active_audit_sink,
                owns_tools=owns_tools,
                owns_run_store=owns_run_store,
                owns_audit_sink=owns_audit_sink,
            )
            application.state.runtime = runtime
            application.state.settings = active_settings
            application.state.llm = active_llm
            application.state.tools = active_tools
            application.state.budget_guard = active_guard
            application.state.auth_service = active_auth
            application.state.rate_limiter = active_limiter
            application.state.graph = compiled_graph
            application.state.run_store = active_run_store
            application.state.conversation_store = active_conversation_store
            application.state.metrics = active_metrics
            application.state.audit_sink = active_audit_sink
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

    async def _purge_expired_runs_on_startup(runtime: _AppRuntime) -> None:
        try:
            purged = runtime.run_store.purge_expired(
                retention_days=runtime.settings.run_retention_days
            )
        except Exception as exc:
            emit_audit_event(
                run_id="startup",
                event_type="runs_purged",
                node="api_startup",
                status="warning",
                details={
                    "retention_days": runtime.settings.run_retention_days,
                    "error": str(exc),
                },
            )
            return
        if purged > 0:
            emit_audit_event(
                run_id="startup",
                event_type="runs_purged",
                node="api_startup",
                status="ok",
                details={
                    "retention_days": runtime.settings.run_retention_days,
                    "purged_count": purged,
                },
            )

    async def _purge_expired_audit_sink_on_startup(runtime: _AppRuntime) -> None:
        if runtime.audit_sink is None:
            return
        try:
            runtime.audit_sink.purge_expired(runtime.settings.audit_retention_days)
        except Exception as exc:
            emit_audit_event(
                run_id="startup",
                event_type="api_error",
                node="api_startup",
                status="warning",
                details={
                    "audit_retention_days": runtime.settings.audit_retention_days,
                    "error": str(exc),
                },
            )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime = await _ensure_runtime(application)
        await _check_pgvector_populated(runtime)
        await _purge_expired_runs_on_startup(runtime)
        await _purge_expired_audit_sink_on_startup(runtime)
        try:
            yield
        finally:
            if runtime.owns_tools:
                close_tool_registry(runtime.tools)
            if runtime.owns_run_store:
                runtime.run_store.close()
            if runtime.audit_sink is not None:
                set_audit_sink(None)
                if runtime.owns_audit_sink:
                    runtime.audit_sink.close()
            for attr in (
                "runtime",
                "settings",
                "llm",
                "tools",
                "budget_guard",
                "auth_service",
                "rate_limiter",
                "graph",
                "run_store",
                "conversation_store",
                "metrics",
                "audit_sink",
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

    _register_exception_handlers(application)

    def _active_settings() -> Settings:
        cached = getattr(application.state, "settings", None)
        if isinstance(cached, Settings):
            return cached
        return settings or get_settings()

    # Middleware order (last added = outermost):
    # SecurityHeaders -> RequestID -> CORS -> BodySizeLimit -> UnhandledError -> routes
    application.add_middleware(UnhandledErrorMiddleware)
    application.add_middleware(BodySizeLimitMiddleware, settings_provider=_active_settings)
    application.add_middleware(LazyCORSMiddleware, settings_provider=_active_settings)
    application.add_middleware(RequestIDMiddleware)
    application.add_middleware(SecurityHeadersMiddleware)

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version=__version__,
        )

    @application.get("/ready", response_model=ReadinessResponse, tags=["system"])
    async def ready(response: Response) -> ReadinessResponse:
        try:
            runtime = await _ensure_runtime(application)
        except Exception:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
            return ReadinessResponse(
                status="not_ready",
                version=__version__,
                checks={
                    "llm": ReadinessCheck(status="error", detail="Runtime initialization failed."),
                    "database": ReadinessCheck(
                        status="error", detail="Runtime initialization failed."
                    ),
                    "mcp": ReadinessCheck(status="error", detail="Runtime initialization failed."),
                },
            )

        checks: dict[str, ReadinessCheck] = {}

        # 1. LLM configuration check (no external paid call during probe)
        llm_provider = getattr(runtime.llm, "provider", "")
        llm_model = getattr(runtime.llm, "model", "")
        llm_creds_ok = (
            runtime.settings.llm_provider != "anthropic" or runtime.settings.anthropic_api_key
        ) and (runtime.settings.llm_provider != "openai" or runtime.settings.openai_api_key)
        if llm_provider and llm_model and llm_creds_ok:
            checks["llm"] = ReadinessCheck(status="ok", detail="configured")
        else:
            checks["llm"] = ReadinessCheck(status="error", detail="LLM provider not configured.")

        # 2. Database check (SQLite read-only probe and pgvector store probe when active)
        db_ok = True
        db_detail = "reachable"
        sql_tool = runtime.tools.get("sql_query")
        if isinstance(sql_tool, SafeSQLTool):
            try:
                if not sql_tool.ping():
                    db_ok = False
                    db_detail = "SQL database check failed."
            except Exception:
                db_ok = False
                db_detail = "SQL database unavailable."

        if db_ok and runtime.settings.retriever_backend == "pgvector":
            rag_tool = runtime.tools.get("rag")
            if isinstance(rag_tool, RAGResearchTool):
                try:
                    async with asyncio.timeout(3.0):
                        await rag_tool.retriever.count_chunks()
                except Exception:
                    db_ok = False
                    db_detail = "pgvector database unavailable."
        elif db_ok and not isinstance(sql_tool, SafeSQLTool):
            db_detail = "in-memory backend ready"

        checks["database"] = ReadinessCheck(
            status="ok" if db_ok else "error",
            detail=db_detail,
        )

        # 3. MCP check (verify backend lists available tools within timeout)
        mcp_tool = runtime.tools.get("mcp")
        if isinstance(mcp_tool, MCPResearchTool):
            try:
                async with asyncio.timeout(3.0):
                    discovered = await mcp_tool.backend.list_tools()
                if discovered:
                    checks["mcp"] = ReadinessCheck(status="ok", detail="reachable")
                else:
                    checks["mcp"] = ReadinessCheck(status="error", detail="No MCP tools available.")
            except Exception:
                checks["mcp"] = ReadinessCheck(status="error", detail="MCP backend unavailable.")
        else:
            checks["mcp"] = ReadinessCheck(status="ok", detail="configured")

        all_ok = all(item.status == "ok" for item in checks.values())
        if not all_ok:
            response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return ReadinessResponse(
            status="ready" if all_ok else "not_ready",
            version=__version__,
            checks=checks,
        )

    async def _require_principal(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> AuthPrincipal:
        runtime = await _ensure_runtime(application)
        try:
            return runtime.auth_service.authenticate_header(authorization)
        except AuthenticationError as exc:
            emit_audit_event(
                run_id=_request_run_id(request),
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

    async def _require_admin_principal(
        request: Request,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> AuthPrincipal:
        if principal.role != "admin":
            emit_audit_event(
                run_id=_request_run_id(request),
                event_type="auth_denied",
                node="api_auth",
                tenant_id=principal.tenant_id,
                status="warning",
                details={
                    "subject": principal.subject,
                    "role": principal.role,
                    "reason": "Admin role required.",
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Admin role required.",
            )
        return principal

    @application.get("/admin/config", response_model=AdminConfigResponse, tags=["admin"])
    async def admin_config(
        principal: Annotated[AuthPrincipal, Depends(_require_admin_principal)],
    ) -> AdminConfigResponse:
        del principal
        runtime = await _ensure_runtime(application)
        return AdminConfigResponse(
            version=__version__,
            config=runtime.settings.public_summary(),
        )

    @application.get("/graph", response_model=GraphStructureResponse, tags=["system"])
    async def graph_topology() -> GraphStructureResponse:
        runtime = await _ensure_runtime(application)
        return runtime.graph_topology

    @application.get("/metrics", tags=["system"])
    async def prometheus_metrics(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> Response:
        runtime = await _ensure_runtime(application)
        if runtime.settings.metrics_auth_required:
            principal = await _require_principal(request, authorization)
            await _require_admin_principal(request, principal)
        return Response(
            content=runtime.metrics.render_prometheus(),
            media_type=PROMETHEUS_CONTENT_TYPE,
        )

    def _authorize_and_rate_limit(
        runtime: _AppRuntime,
        run_id: str,
        payload: ResearchRequest,
        principal: AuthPrincipal,
    ) -> tuple[str | None, dict[str, str]]:
        try:
            effective_tenant_id = resolve_effective_tenant(principal, payload.tenant_id)
        except AuthorizationError as exc:
            emit_audit_event(
                run_id=run_id,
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
                run_id=run_id,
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
        return effective_tenant_id, decision.response_headers()

    @application.post("/research", response_model=ResearchResponse, tags=["research"])
    async def research(
        request: Request,
        payload: ResearchRequest,
        response: Response,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> ResearchResponse:
        runtime = await _ensure_runtime(application)
        run_id = _request_run_id(request)
        trace_id = normalize_trace_id(parse_traceparent_header(request.headers.get("traceparent")))
        effective_tenant_id, rl_headers = _authorize_and_rate_limit(
            runtime, run_id, payload, principal
        )
        for header_name, header_val in rl_headers.items():
            response.headers[header_name] = header_val
        response.headers["X-Trace-ID"] = trace_id

        history = (
            runtime.conversation_store.get_history(
                payload.conversation_id,
                tenant_id=effective_tenant_id,
                max_turns=runtime.settings.conversation_max_turns,
            )
            if payload.conversation_id
            else []
        )

        result = await run_research(
            payload.query,
            depth=payload.depth,
            llm=runtime.llm,
            tools=runtime.tools,
            settings=runtime.settings,
            tenant_id=effective_tenant_id,
            conversation_id=payload.conversation_id,
            conversation_history=history,
            budget_guard=runtime.budget_guard,
            graph=runtime.graph,
            run_id=run_id,
            trace_id=trace_id,
            metrics=runtime.metrics,
            pricing_overrides=runtime.pricing_overrides,
        )
        runtime.run_store.save_run(result, tenant_id=effective_tenant_id)
        if payload.conversation_id:
            runtime.conversation_store.append_turn(
                payload.conversation_id,
                ConversationTurn(
                    run_id=result.run_id,
                    query=result.query,
                    executive_summary=result.report.executive_summary,
                    tools_used=list(result.plan.tools),
                ),
                tenant_id=effective_tenant_id,
            )

        return ResearchResponse(
            run_id=result.run_id,
            trace_id=result.trace_id,
            conversation_id=result.conversation_id,
            depth=result.depth,
            rounds_executed=result.rounds_executed,
            query=result.query,
            plan=result.plan,
            evidence=result.evidence,
            report=result.report,
            citation_validation=result.citation_validation,
            total_tokens=result.total_tokens,
            estimated_cost_usd=result.estimated_cost_usd,
            steps_executed=result.steps_executed,
            tool_calls_executed=result.tool_calls_executed,
            total_duration_ms=result.total_duration_ms,
            errors=result.errors,
            markdown=result.to_markdown() if payload.include_markdown else None,
            audit_trail=result.audit_trail if payload.include_audit_trail else [],
        )

    @application.post("/research/stream", tags=["research"])
    async def research_stream(
        request: Request,
        payload: ResearchRequest,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> StreamingResponse:
        runtime = await _ensure_runtime(application)
        run_id = _request_run_id(request)
        trace_id = normalize_trace_id(parse_traceparent_header(request.headers.get("traceparent")))
        effective_tenant_id, rl_headers = _authorize_and_rate_limit(
            runtime, run_id, payload, principal
        )

        history = (
            runtime.conversation_store.get_history(
                payload.conversation_id,
                tenant_id=effective_tenant_id,
                max_turns=runtime.settings.conversation_max_turns,
            )
            if payload.conversation_id
            else []
        )

        def _on_stream_complete(res: Any) -> None:
            runtime.run_store.save_run(res, tenant_id=effective_tenant_id)
            if payload.conversation_id:
                runtime.conversation_store.append_turn(
                    payload.conversation_id,
                    ConversationTurn(
                        run_id=res.run_id,
                        query=res.query,
                        executive_summary=res.report.executive_summary,
                        tools_used=list(res.plan.tools),
                    ),
                    tenant_id=effective_tenant_id,
                )

        async def _sse_body() -> AsyncIterator[str]:
            async for event in stream_research(
                payload.query,
                depth=payload.depth,
                llm=runtime.llm,
                tools=runtime.tools,
                settings=runtime.settings,
                tenant_id=effective_tenant_id,
                conversation_id=payload.conversation_id,
                conversation_history=history,
                budget_guard=runtime.budget_guard,
                graph=runtime.graph,
                run_id=run_id,
                trace_id=trace_id,
                metrics=runtime.metrics,
                pricing_overrides=runtime.pricing_overrides,
                include_markdown=payload.include_markdown,
                include_audit_trail=payload.include_audit_trail,
                on_complete=_on_stream_complete,
            ):
                yield event.to_sse()

        sse_headers = {
            **rl_headers,
            "X-Trace-ID": trace_id,
            "Cache-Control": "no-cache, no-store",
            "X-Accel-Buffering": "no",
        }
        return StreamingResponse(
            _sse_body(),
            media_type="text/event-stream",
            headers=sse_headers,
        )

    def _run_scope_for_principal(
        principal: AuthPrincipal,
        requested_tenant_id: str | None,
        run_id: str,
    ) -> tuple[str | None, bool]:
        if principal.role == "admin":
            return requested_tenant_id, True
        if requested_tenant_id is not None and requested_tenant_id != principal.tenant_id:
            emit_audit_event(
                run_id=run_id,
                event_type="auth_denied",
                node="api_auth",
                tenant_id=principal.tenant_id,
                status="warning",
                details={
                    "subject": principal.subject,
                    "role": principal.role,
                    "requested_tenant_id": requested_tenant_id,
                    "reason": "Cross-tenant run history access is forbidden.",
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-tenant run history access is forbidden for non-admin credentials.",
            )
        return principal.tenant_id, False

    @application.get("/runs", response_model=PaginatedRunsResponse, tags=["runs"])
    async def list_runs(
        request: Request,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0)] = 0,
        search: Annotated[str | None, Query(max_length=200)] = None,
        tenant_id: Annotated[str | None, Query(max_length=128)] = None,
    ) -> PaginatedRunsResponse:
        runtime = await _ensure_runtime(application)
        scoped_tenant, include_all = _run_scope_for_principal(
            principal,
            tenant_id,
            _request_run_id(request),
        )
        page = runtime.run_store.list_runs(
            tenant_id=scoped_tenant,
            include_all_tenants=include_all,
            search=search,
            limit=limit,
            offset=offset,
        )
        return PaginatedRunsResponse(
            items=page.items,
            total=page.total,
            limit=page.limit,
            offset=page.offset,
        )

    @application.get("/runs/{run_id}", response_model=RunDetailResponse, tags=["runs"])
    async def get_run_detail(
        run_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> RunDetailResponse:
        runtime = await _ensure_runtime(application)
        include_all = principal.role == "admin"
        record = runtime.run_store.get_run(
            run_id,
            tenant_id=None if include_all else principal.tenant_id,
            include_all_tenants=include_all,
        )
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{run_id}' not found.",
            )
        res = record.result
        return RunDetailResponse(
            run_id=record.run_id,
            trace_id=res.trace_id or None,
            conversation_id=res.conversation_id,
            depth=res.depth,
            rounds_executed=res.rounds_executed,
            tenant_id=record.tenant_id,
            status=record.status,
            created_at=record.created_at,
            query=res.query,
            plan=res.plan,
            evidence=res.evidence,
            report=res.report,
            citation_validation=res.citation_validation,
            total_tokens=res.total_tokens,
            estimated_cost_usd=res.estimated_cost_usd,
            steps_executed=res.steps_executed,
            tool_calls_executed=res.tool_calls_executed,
            total_duration_ms=res.total_duration_ms,
            errors=res.errors,
            markdown=res.to_markdown(),
            audit_trail=res.audit_trail,
        )

    @application.delete("/runs/{run_id}", response_model=RunDeleteResponse, tags=["runs"])
    async def delete_run_record(
        request: Request,
        run_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> RunDeleteResponse:
        runtime = await _ensure_runtime(application)
        include_all = principal.role == "admin"
        deleted = runtime.run_store.delete_run(
            run_id,
            tenant_id=None if include_all else principal.tenant_id,
            include_all_tenants=include_all,
        )
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{run_id}' not found.",
            )
        emit_audit_event(
            run_id=_request_run_id(request),
            event_type="run_deleted",
            node="api_runs",
            tenant_id=principal.tenant_id,
            status="ok",
            details={"deleted_run_id": run_id, "subject": principal.subject},
        )
        return RunDeleteResponse(deleted=True, run_id=run_id)

    @application.get("/runs/{run_id}/audit", response_model=RunAuditResponse, tags=["runs"])
    async def get_run_audit(
        run_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> RunAuditResponse:
        runtime = await _ensure_runtime(application)
        include_all = principal.role == "admin"
        record = runtime.run_store.get_run(
            run_id,
            tenant_id=None if include_all else principal.tenant_id,
            include_all_tenants=include_all,
        )
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{run_id}' not found.",
            )
        return RunAuditResponse(
            run_id=record.run_id,
            tenant_id=record.tenant_id,
            audit_trail=record.result.audit_trail,
        )

    @application.get("/runs/{run_id}/export", tags=["runs"])
    async def export_run(
        run_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
        format: ExportFormat = "md",
    ) -> Response:
        runtime = await _ensure_runtime(application)
        include_all = principal.role == "admin"
        record = runtime.run_store.get_run(
            run_id,
            tenant_id=None if include_all else principal.tenant_id,
            include_all_tenants=include_all,
        )
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Run '{run_id}' not found.",
            )

        safe_id = "".join(ch for ch in record.run_id if ch.isalnum() or ch in "._-") or "run"
        if format == "md":
            return Response(
                content=record.result.to_markdown(),
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="research-run-{safe_id}.md"'
                },
            )
        if format == "json":
            return Response(
                content=record.model_dump_json(indent=2),
                media_type="application/json",
                headers={
                    "Content-Disposition": f'attachment; filename="research-run-{safe_id}.json"'
                },
            )
        pdf_bytes = render_run_pdf(record)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="research-run-{safe_id}.pdf"'},
        )

    def _require_rag_tool(runtime: _AppRuntime) -> RAGResearchTool:
        rag_tool = runtime.tools.get("rag")
        if not isinstance(rag_tool, RAGResearchTool):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="RAG document store is not configured on this instance.",
            )
        return rag_tool

    async def _run_document_ingestion_job(
        runtime: _AppRuntime,
        job_id: str,
        doc: Document,
        run_id: str,
    ) -> None:
        job = runtime.document_jobs.get(job_id)
        if job is None:
            return
        started = time.perf_counter()
        runtime.document_jobs[job_id] = job.model_copy(update={"status": "processing"})
        try:
            rag_tool = _require_rag_tool(runtime)
            await rag_tool.ensure_initialized()
            await rag_tool.retriever.delete_document(
                doc.doc_id,
                tenant_id=doc.tenant_id,
                include_all_tenants=doc.tenant_id is None,
            )
            chunks_indexed = await rag_tool.retriever.ingest_documents([doc])
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            runtime.document_jobs[job_id] = runtime.document_jobs[job_id].model_copy(
                update={
                    "status": "completed",
                    "chunks_indexed": chunks_indexed,
                    "completed_at": datetime.now(UTC),
                }
            )
            emit_audit_event(
                run_id=run_id,
                event_type="rag_ingested",
                node="api_documents",
                tenant_id=doc.tenant_id,
                duration_ms=duration_ms,
                status="ok",
                details={
                    "job_id": job_id,
                    "doc_id": doc.doc_id,
                    "chunks_indexed": chunks_indexed,
                    "data_subject_id": doc.data_subject_id,
                },
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            runtime.document_jobs[job_id] = runtime.document_jobs[job_id].model_copy(
                update={
                    "status": "failed",
                    "error": "Document ingestion failed.",
                    "completed_at": datetime.now(UTC),
                }
            )
            emit_audit_event(
                run_id=run_id,
                event_type="api_error",
                node="api_documents",
                tenant_id=doc.tenant_id,
                duration_ms=duration_ms,
                status="error",
                details={
                    "job_id": job_id,
                    "doc_id": doc.doc_id,
                    "error": str(exc),
                },
            )

    @application.post(
        "/documents",
        response_model=DocumentIngestionJob,
        status_code=status.HTTP_202_ACCEPTED,
        tags=["documents"],
    )
    async def upload_document(
        request: Request,
        background_tasks: BackgroundTasks,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
        file: Annotated[UploadFile, File(...)],
        data_subject_id: Annotated[str | None, Form()] = None,
        title: Annotated[str | None, Form()] = None,
        doc_id: Annotated[str | None, Form()] = None,
        tenant_id: Annotated[str | None, Form()] = None,
    ) -> DocumentIngestionJob:
        runtime = await _ensure_runtime(application)
        _require_rag_tool(runtime)
        run_id = _request_run_id(request)
        try:
            effective_tenant_id = resolve_effective_tenant(principal, tenant_id)
        except AuthorizationError as exc:
            emit_audit_event(
                run_id=run_id,
                event_type="auth_denied",
                node="api_auth",
                tenant_id=principal.tenant_id,
                status="warning",
                details={
                    "subject": principal.subject,
                    "role": principal.role,
                    "requested_tenant_id": tenant_id,
                    "reason": str(exc),
                },
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=str(exc),
            ) from exc

        max_bytes = runtime.settings.max_document_upload_bytes
        raw_bytes = await file.read(max_bytes + 1)
        try:
            document = parse_uploaded_document(
                filename=file.filename or "",
                raw_bytes=raw_bytes,
                tenant_id=effective_tenant_id,
                data_subject_id=data_subject_id,
                title=title,
                doc_id=doc_id,
                content_type=file.content_type,
                max_bytes=max_bytes,
            )
        except DocumentTooLargeError as exc:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=str(exc),
            ) from exc
        except UnsupportedDocumentTypeError as exc:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=str(exc),
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc
        finally:
            await file.close()

        job_id = f"job-{uuid.uuid4().hex[:12]}"
        job = DocumentIngestionJob(
            job_id=job_id,
            doc_id=document.doc_id,
            filename=str(document.metadata.get("source_file", file.filename or document.doc_id)),
            tenant_id=effective_tenant_id,
            data_subject_id=document.data_subject_id,
            status="pending",
        )
        runtime.document_jobs[job_id] = job
        background_tasks.add_task(_run_document_ingestion_job, runtime, job_id, document, run_id)
        return job

    @application.get(
        "/documents/jobs/{job_id}",
        response_model=DocumentIngestionJob,
        tags=["documents"],
    )
    async def get_document_job(
        job_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> DocumentIngestionJob:
        runtime = await _ensure_runtime(application)
        job = runtime.document_jobs.get(job_id)
        if job is None or (principal.role != "admin" and job.tenant_id != principal.tenant_id):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ingestion job '{job_id}' not found.",
            )
        return job

    @application.get("/documents", response_model=DocumentListResponse, tags=["documents"])
    async def list_documents(
        request: Request,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
        data_subject_id: Annotated[str | None, Query(max_length=256)] = None,
        tenant_id: Annotated[str | None, Query(max_length=128)] = None,
    ) -> DocumentListResponse:
        runtime = await _ensure_runtime(application)
        rag_tool = _require_rag_tool(runtime)
        scoped_tenant, include_all = _run_scope_for_principal(
            principal,
            tenant_id,
            _request_run_id(request),
        )
        await rag_tool.ensure_initialized()
        items = await rag_tool.retriever.list_documents(
            tenant_id=scoped_tenant,
            include_all_tenants=include_all,
            data_subject_id=data_subject_id,
        )
        return DocumentListResponse(items=items, total=len(items))

    @application.delete(
        "/documents/{doc_id}",
        response_model=DocumentDeleteResponse,
        tags=["documents"],
    )
    async def delete_document_record(
        request: Request,
        doc_id: str,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> DocumentDeleteResponse:
        runtime = await _ensure_runtime(application)
        rag_tool = _require_rag_tool(runtime)
        await rag_tool.ensure_initialized()
        include_all = principal.role == "admin"
        deleted_chunks = await rag_tool.retriever.delete_document(
            doc_id,
            tenant_id=None if include_all else principal.tenant_id,
            include_all_tenants=include_all,
        )
        if not deleted_chunks:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Document '{doc_id}' not found.",
            )
        emit_audit_event(
            run_id=_request_run_id(request),
            event_type="document_deleted",
            node="api_documents",
            tenant_id=principal.tenant_id,
            status="ok",
            details={
                "doc_id": doc_id,
                "deleted_chunk_count": len(deleted_chunks),
                "subject": principal.subject,
            },
        )
        return DocumentDeleteResponse(
            deleted=True,
            doc_id=doc_id,
            deleted_chunk_ids=deleted_chunks,
        )

    @application.post("/gdpr/erasure", response_model=GDPRErasureResponse, tags=["gdpr"])
    async def gdpr_erasure(
        request: Request,
        payload: GDPRErasureRequest,
        principal: Annotated[AuthPrincipal, Depends(_require_principal)],
    ) -> GDPRErasureResponse:
        runtime = await _ensure_runtime(application)
        rag_tool = _require_rag_tool(runtime)
        run_id = _request_run_id(request)
        try:
            effective_tenant_id = resolve_effective_tenant(principal, payload.tenant_id)
        except AuthorizationError as exc:
            emit_audit_event(
                run_id=run_id,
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

        await rag_tool.ensure_initialized()
        vector_record = await rag_tool.retriever.erase_data_subject(
            payload.data_subject_id,
            tenant_id=effective_tenant_id,
        )
        run_receipt = runtime.run_store.erase_by_data_subject(
            payload.data_subject_id,
            tenant_id=effective_tenant_id,
        )
        verified_absent = vector_record.verified_absent and run_receipt.verified_absent

        emit_audit_event(
            run_id=run_id,
            event_type="gdpr_erasure",
            node="api_gdpr",
            tenant_id=effective_tenant_id,
            status="ok" if verified_absent else "warning",
            details={
                "data_subject_id": payload.data_subject_id,
                "deleted_chunk_count": len(vector_record.deleted_chunk_ids),
                "deleted_run_count": len(run_receipt.deleted_run_ids),
                "verified_absent": verified_absent,
                "subject": principal.subject,
            },
        )
        return GDPRErasureResponse(
            data_subject_id=vector_record.data_subject_id,
            tenant_id=vector_record.tenant_id,
            deleted_chunk_ids=vector_record.deleted_chunk_ids,
            index_compacted=vector_record.index_compacted,
            verified_absent=verified_absent,
            erased_at=vector_record.erased_at,
            deleted_run_ids=run_receipt.deleted_run_ids,
            runs_verified_absent=run_receipt.verified_absent,
        )

    return application


app = create_app()
