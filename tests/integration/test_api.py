"""Integration tests for the FastAPI HTTP interface (/health, /graph, /research)."""

import importlib
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from enterprise_research_agent.api import (
    TenantRateLimiter,
    create_app,
    hash_api_key,
    issue_jwt,
)
from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph import builder as graph_builder_module
from enterprise_research_agent.llm.errors import LLMStructuredOutputError, LLMTimeoutError
from enterprise_research_agent.observability import AUDIT_LOGGER_NAME
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import InMemoryHybridStore
from enterprise_research_agent.schemas.llm import LLMMessage, StructuredResult, TextResult
from enterprise_research_agent.security import (
    BudgetGuard,
    MCPPolicyViolation,
    SQLPolicyViolation,
)
from enterprise_research_agent.storage import SQLiteRunStore
from enterprise_research_agent.tools import (
    MCPResearchTool,
    RAGResearchTool,
    SafeSQLTool,
    create_stub_tool_registry,
)

api_app_module = importlib.import_module("enterprise_research_agent.api.app")

ACME_API_KEY = "era_test_acme_key_001"
BETA_API_KEY = "era_test_beta_key_002"
ADMIN_API_KEY = "era_test_admin_key_003"
TEST_JWT_SECRET = "era-test-jwt-signing-secret"


def _auth_settings(**overrides: Any) -> Settings:
    keys_payload = json.dumps(
        [
            {
                "key_id": "acme-key",
                "key_hash": hash_api_key(ACME_API_KEY),
                "tenant_id": "acme",
                "role": "user",
            },
            {
                "key_id": "beta-key",
                "key_hash": hash_api_key(BETA_API_KEY),
                "tenant_id": "beta-corp",
                "role": "user",
            },
            {
                "key_id": "admin-key",
                "key_hash": hash_api_key(ADMIN_API_KEY),
                "tenant_id": None,
                "role": "admin",
            },
        ]
    )
    return Settings(
        api_auth_keys=SecretStr(keys_payload),
        api_jwt_secret=SecretStr(TEST_JWT_SECRET),
        **overrides,
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_health_and_graph_endpoints_return_minimal_liveness_and_mermaid() -> None:
    application = create_app(settings=Settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        health_res = await client.get("/health")
        assert health_res.status_code == 200
        health_data = health_res.json()
        assert set(health_data.keys()) == {"status", "version"}
        assert health_data["status"] == "ok"
        assert health_data["version"]

        graph_res = await client.get("/graph")
        assert graph_res.status_code == 200
        graph_data = graph_res.json()
        assert "router" in graph_data["nodes"]
        assert "execute_tool" in graph_data["nodes"]
        assert "validate_citations" in graph_data["nodes"]
        assert "repair_report" in graph_data["nodes"]
        assert "router" in graph_data["mermaid"]


async def test_research_endpoint_runs_multisource_pipeline_with_tenant_isolation() -> None:
    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # tenant_id is intentionally omitted from body and derived strictly from the Bearer token.
        res = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={
                "query": "Compara ventas de 2025 con tendencias del mercado europeo y CRM",
                "include_markdown": True,
                "include_audit_trail": True,
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["run_id"]
        assert body["citation_validation"]["is_valid"] is True
        assert body["markdown"] is not None
        assert "## Sources" in body["markdown"]
        assert body["audit_trail"][0]["event_type"] == "run_started"
        assert body["audit_trail"][0]["tenant_id"] == "acme"
        assert body["audit_trail"][-1]["event_type"] == "run_completed"
        assert all("beta_tenant_confidential" not in ev["origin_id"] for ev in body["evidence"])


async def test_research_endpoint_enforces_bearer_auth_jwt_and_blocks_cross_tenant_override() -> (
    None
):
    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Missing token -> 401
        no_auth = await client.post("/research", json={"query": "Compara ventas"})
        assert no_auth.status_code == 401
        assert no_auth.headers.get("www-authenticate") == "Bearer"

        # 2. Invalid token -> 401
        bad_auth = await client.post(
            "/research",
            headers=_bearer("era_test_invalid_token"),
            json={"query": "Compara ventas"},
        )
        assert bad_auth.status_code == 401

        # 3. ACME user trying to request beta-corp in body -> 403 Forbidden
        spoof_res = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={
                "query": "Check internal documents about Project Horizon acquisition",
                "tenant_id": "beta-corp",
            },
        )
        assert spoof_res.status_code == 403
        spoof_err = spoof_res.json()["error"]
        assert spoof_err["code"] == "authorization_denied"
        assert "cross-tenant" in spoof_err["message"].lower()
        assert spoof_err["run_id"] == spoof_res.headers["x-request-id"]

        # 4. Signed HS256 JWT derives beta-corp tenant automatically
        beta_jwt = issue_jwt(
            subject="analyst@beta.example",
            tenant_id="beta-corp",
            role="user",
            secret=TEST_JWT_SECRET,
        )
        jwt_res = await client.post(
            "/research",
            headers=_bearer(beta_jwt),
            json={"query": "Check internal documents about Project Horizon acquisition"},
        )
        assert jwt_res.status_code == 200
        jwt_body = jwt_res.json()
        assert jwt_body["audit_trail"][0]["tenant_id"] == "beta-corp"
        assert any("beta_tenant_confidential" in ev["origin_id"] for ev in jwt_body["evidence"])

        # 5. Admin token is explicitly allowed to scope tenant_id via request body
        admin_res = await client.post(
            "/research",
            headers=_bearer(ADMIN_API_KEY),
            json={
                "query": "Check internal documents about Project Horizon acquisition",
                "tenant_id": "beta-corp",
            },
        )
        assert admin_res.status_code == 200
        assert any(
            "beta_tenant_confidential" in ev["origin_id"] for ev in admin_res.json()["evidence"]
        )

    # 6. App without configured credentials fails closed with 401
    unconfigured_app = create_app(settings=Settings())
    unconfigured_transport = httpx.ASGITransport(app=unconfigured_app)
    async with httpx.AsyncClient(
        transport=unconfigured_transport,
        base_url="http://testserver",
    ) as client:
        denied = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Compara ventas"},
        )
        assert denied.status_code == 401


async def test_research_endpoint_returns_429_when_budget_exceeded_and_422_on_blank_query() -> None:
    tight_app = create_app(
        settings=_auth_settings(),
        budget_guard=BudgetGuard(max_steps=2, max_tokens=16_000),
    )
    transport = httpx.ASGITransport(app=tight_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        blank_res = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "   "},
        )
        assert blank_res.status_code == 422
        assert blank_res.json()["error"]["code"] == "validation_error"
        assert blank_res.json()["error"]["run_id"] == blank_res.headers["x-request-id"]

        budget_res = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Compara ventas de 2025 con documentos internos"},
        )
        assert budget_res.status_code == 429
        budget_err = budget_res.json()["error"]
        assert budget_err["code"] == "budget_exceeded"
        assert "budget exceeded" in budget_err["message"].lower()
        assert budget_err["run_id"] == budget_res.headers["x-request-id"]


async def test_lifespan_builds_tools_and_graph_once_across_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry_calls = 0
    graph_calls = 0
    ingest_calls = 0

    real_create_registry = api_app_module.create_tool_registry
    real_build_graph = api_app_module.build_research_graph
    real_ingest_directory = RAGRetriever.ingest_directory

    def _counting_registry(*args: Any, **kwargs: Any) -> Any:
        nonlocal registry_calls
        registry_calls += 1
        return real_create_registry(*args, **kwargs)

    def _counting_graph(*args: Any, **kwargs: Any) -> Any:
        nonlocal graph_calls
        graph_calls += 1
        return real_build_graph(*args, **kwargs)

    async def _counting_ingest(self: RAGRetriever, *args: Any, **kwargs: Any) -> int:
        nonlocal ingest_calls
        ingest_calls += 1
        return await real_ingest_directory(self, *args, **kwargs)

    monkeypatch.setattr(api_app_module, "create_tool_registry", _counting_registry)
    monkeypatch.setattr(graph_builder_module, "create_tool_registry", _counting_registry)
    monkeypatch.setattr(api_app_module, "build_research_graph", _counting_graph)
    monkeypatch.setattr(graph_builder_module, "build_research_graph", _counting_graph)
    monkeypatch.setattr(RAGRetriever, "ingest_directory", _counting_ingest)

    application = create_app(settings=_auth_settings())
    assert registry_calls == 0
    assert graph_calls == 0

    sql_tool_ref: SafeSQLTool | None = None
    async with application.router.lifespan_context(application):
        assert registry_calls == 1
        assert graph_calls == 1
        assert ingest_calls == 0
        assert hasattr(application.state, "tools")
        assert hasattr(application.state, "graph")
        assert isinstance(application.state.tools["sql_query"], SafeSQLTool)
        sql_tool_ref = application.state.tools["sql_query"]

        transport = httpx.ASGITransport(app=application)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            first_res = await client.post(
                "/research",
                headers=_bearer(ACME_API_KEY),
                json={"query": "Compara ventas de 2025 con documentos internos"},
            )
            second_res = await client.post(
                "/research",
                headers=_bearer(BETA_API_KEY),
                json={"query": "Check internal documents about Project Horizon acquisition"},
            )
            first_graph = await client.get("/graph")
            second_graph = await client.get("/graph")

        assert first_res.status_code == 200
        assert second_res.status_code == 200
        assert any(
            "beta_tenant_confidential" in ev["origin_id"] for ev in second_res.json()["evidence"]
        )
        assert first_graph.status_code == 200
        assert second_graph.status_code == 200
        assert first_graph.json() == second_graph.json()
        assert registry_calls == 1
        assert graph_calls == 1
        assert ingest_calls == 1

    assert not hasattr(application.state, "tools")
    assert not hasattr(application.state, "graph")
    assert sql_tool_ref is not None
    with pytest.raises(sqlite3.ProgrammingError):
        sql_tool_ref.execute_sql("SELECT COUNT(*) FROM regions")


async def test_graph_and_research_do_not_recompile_without_lifespan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry_calls = 0
    graph_calls = 0
    ingest_calls = 0

    real_create_registry = api_app_module.create_tool_registry
    real_build_graph = api_app_module.build_research_graph
    real_ingest_directory = RAGRetriever.ingest_directory

    def _counting_registry(*args: Any, **kwargs: Any) -> Any:
        nonlocal registry_calls
        registry_calls += 1
        return real_create_registry(*args, **kwargs)

    def _counting_graph(*args: Any, **kwargs: Any) -> Any:
        nonlocal graph_calls
        graph_calls += 1
        return real_build_graph(*args, **kwargs)

    async def _counting_ingest(self: RAGRetriever, *args: Any, **kwargs: Any) -> int:
        nonlocal ingest_calls
        ingest_calls += 1
        return await real_ingest_directory(self, *args, **kwargs)

    monkeypatch.setattr(api_app_module, "create_tool_registry", _counting_registry)
    monkeypatch.setattr(graph_builder_module, "create_tool_registry", _counting_registry)
    monkeypatch.setattr(api_app_module, "build_research_graph", _counting_graph)
    monkeypatch.setattr(graph_builder_module, "build_research_graph", _counting_graph)
    monkeypatch.setattr(RAGRetriever, "ingest_directory", _counting_ingest)

    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        g1 = await client.get("/graph")
        g2 = await client.get("/graph")
        r1 = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Resume documentos internos de ventas"},
        )
        r2 = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Resume politica interna AI Act"},
        )

    assert g1.status_code == 200
    assert g2.status_code == 200
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert registry_calls == 1
    assert graph_calls == 1
    assert ingest_calls == 1


async def test_lifespan_does_not_create_or_close_injected_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _forbidden_registry(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("create_tool_registry should not be called when tools are injected")

    monkeypatch.setattr(api_app_module, "create_tool_registry", _forbidden_registry)
    monkeypatch.setattr(graph_builder_module, "create_tool_registry", _forbidden_registry)

    custom_tools = create_stub_tool_registry()
    caller_sql = SafeSQLTool()
    custom_tools["sql_query"] = caller_sql

    application = create_app(settings=Settings(), tools=custom_tools)
    async with application.router.lifespan_context(application):
        assert application.state.tools is custom_tools

    # Caller-injected tools must remain open after app shutdown.
    evidence = caller_sql.execute_sql("SELECT COUNT(*) AS cnt FROM regions")
    assert "4" in evidence.content
    caller_sql.close()


async def test_pgvector_startup_emits_structured_warning_when_store_is_empty(
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    empty_rag = RAGResearchTool(retriever=RAGRetriever(store=InMemoryHybridStore()))
    tools = create_stub_tool_registry()
    tools["rag"] = empty_rag

    pg_settings = Settings(
        retriever_backend="pgvector",
        database_url=SecretStr("postgresql://user:supersecret@localhost:5432/researchdb"),
    )
    application = create_app(settings=pg_settings, tools=tools)

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with application.router.lifespan_context(application):
            pass

    warning_events = [json.loads(rec.message) for rec in caplog.records]
    assert any(
        ev["event_type"] == "rag_store_empty"
        and ev["status"] == "warning"
        and ev["details"]["retriever_backend"] == "pgvector"
        and ev["details"]["chunk_count"] == 0
        for ev in warning_events
    )


async def test_pgvector_startup_skips_warning_when_chunks_exist_and_redacts_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    class _PopulatedStore(InMemoryHybridStore):
        async def count_chunks(self) -> int:
            return 12

    class _BrokenStore(InMemoryHybridStore):
        async def count_chunks(self) -> int:
            raise RuntimeError(
                "relation document_chunks does not exist on postgresql://admin:secretpw@db:5432/app"
            )

    pg_settings = Settings(
        retriever_backend="pgvector",
        database_url=SecretStr("postgresql://admin:secretpw@db:5432/app"),
    )

    populated_tools = create_stub_tool_registry()
    populated_tools["rag"] = RAGResearchTool(retriever=RAGRetriever(store=_PopulatedStore()))
    populated_store = SQLiteRunStore()
    populated_app = create_app(
        settings=pg_settings,
        tools=populated_tools,
        run_store=populated_store,
    )

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with populated_app.router.lifespan_context(populated_app):
            pass
    populated_store.close()
    assert not caplog.records

    broken_tools = create_stub_tool_registry()
    broken_tools["rag"] = RAGResearchTool(retriever=RAGRetriever(store=_BrokenStore()))
    broken_store = SQLiteRunStore()
    broken_app = create_app(
        settings=pg_settings,
        tools=broken_tools,
        run_store=broken_store,
    )

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with broken_app.router.lifespan_context(broken_app):
            pass
    broken_store.close()

    assert caplog.records
    logged = json.loads(caplog.records[-1].message)
    assert logged["event_type"] == "rag_store_empty"
    assert logged["status"] == "warning"
    assert "secretpw" not in json.dumps(logged)


async def test_cors_preflight_allows_explicit_origin_and_blocks_unlisted_origins() -> None:
    app_with_cors = create_app(
        settings=_auth_settings(cors_allowed_origins=["https://app.example.com"]),
    )
    transport = httpx.ASGITransport(app=app_with_cors)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        allowed = await client.options(
            "/research",
            headers={
                "Origin": "https://app.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type",
            },
        )
        assert allowed.status_code == 200
        assert allowed.headers.get("access-control-allow-origin") == "https://app.example.com"
        assert allowed.headers.get("access-control-allow-credentials") == "true"

        denied = await client.options(
            "/research",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert denied.status_code == 400
        assert "access-control-allow-origin" not in denied.headers

    # Default app with empty CORS_ALLOWED_ORIGINS blocks cross-origin preflights.
    closed_app = create_app(settings=_auth_settings())
    closed_transport = httpx.ASGITransport(app=closed_app)
    async with httpx.AsyncClient(
        transport=closed_transport, base_url="http://testserver"
    ) as client:
        blocked = await client.options(
            "/research",
            headers={
                "Origin": "https://app.example.com",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in blocked.headers


async def test_per_tenant_rate_limit_returns_429_without_blocking_other_tenants(
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    now = [100.0]
    limiter = TenantRateLimiter(max_requests=2, window_seconds=60, clock=lambda: now[0])
    application = create_app(settings=_auth_settings(), rate_limiter=limiter)
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Resumen ventas"},
        )
        assert r1.status_code == 200
        assert r1.headers.get("x-ratelimit-limit") == "2"
        assert r1.headers.get("x-ratelimit-remaining") == "1"

        r2 = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Resumen ventas"},
        )
        assert r2.status_code == 200
        assert r2.headers.get("x-ratelimit-remaining") == "0"

        with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
            r3 = await client.post(
                "/research",
                headers=_bearer(ACME_API_KEY),
                json={"query": "Resumen ventas"},
            )
        assert r3.status_code == 429
        r3_err = r3.json()["error"]
        assert r3_err["code"] == "rate_limit_exceeded"
        assert "rate limit exceeded" in r3_err["message"].lower()
        assert r3_err["run_id"] == r3.headers["x-request-id"]
        assert int(r3.headers["retry-after"]) >= 1
        assert any(
            json.loads(rec.message)["event_type"] == "rate_limit_exceeded" for rec in caplog.records
        )

        # Separate tenant maintains its own independent rate-limit bucket.
        beta_res = await client.post(
            "/research",
            headers=_bearer(BETA_API_KEY),
            json={"query": "Resumen ventas"},
        )
        assert beta_res.status_code == 200
        assert beta_res.headers.get("x-ratelimit-remaining") == "1"

        # Once the sliding window expires, ACME can issue requests again.
        now[0] += 61.0
        r4 = await client.post(
            "/research",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Resumen ventas"},
        )
        assert r4.status_code == 200


async def test_request_body_size_cap_returns_413_and_security_headers_are_applied() -> None:
    application = create_app(
        settings=_auth_settings(max_request_body_bytes=300),
    )
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        health_res = await client.get("/health")
        assert health_res.status_code == 200
        for expected_header, expected_value in (
            ("x-content-type-options", "nosniff"),
            ("x-frame-options", "DENY"),
            ("referrer-policy", "no-referrer"),
            ("cache-control", "no-store"),
            ("content-security-policy", "default-src 'none'; frame-ancestors 'none'"),
        ):
            assert health_res.headers.get(expected_header) == expected_value
        assert "permissions-policy" in health_res.headers

        # Swagger /docs skips strict default-src 'none' CSP while keeping baseline headers.
        docs_res = await client.get("/docs")
        assert docs_res.status_code == 200
        assert docs_res.headers.get("x-content-type-options") == "nosniff"
        assert "content-security-policy" not in docs_res.headers

        # Oversized body with Content-Length header -> 413 + security headers.
        oversized_payload = json.dumps({"query": "x" * 500})
        too_large = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "Content-Type": "application/json"},
            content=oversized_payload,
        )
        assert too_large.status_code == 413
        too_large_err = too_large.json()["error"]
        assert too_large_err["code"] == "request_too_large"
        assert "maximum allowed size" in too_large_err["message"].lower()
        assert too_large_err["run_id"] == too_large.headers["x-request-id"]
        assert too_large.headers.get("x-content-type-options") == "nosniff"

        # Oversized streamed body without Content-Length -> also caught and rejected with 413.
        async def _chunked_body() -> AsyncIterator[bytes]:
            yield b'{"query": "'
            yield b"a" * 200
            yield b"b" * 200
            yield b'"}'

        streamed_large = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "Content-Type": "application/json"},
            content=_chunked_body(),
        )
        assert streamed_large.status_code == 413
        assert streamed_large.json()["error"]["code"] == "request_too_large"


class _RaisingLLM:
    provider = "fake-upstream"
    model = "fake-model"

    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def generate_text(
        self,
        messages: Sequence[LLMMessage],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> TextResult:
        del messages, temperature, max_tokens
        raise self._exc

    async def generate_structured[TModel: BaseModel](
        self,
        messages: Sequence[LLMMessage],
        schema: type[TModel],
        *,
        temperature: float = 0.0,
        max_tokens: int = 1024,
    ) -> StructuredResult[TModel]:
        del messages, schema, temperature, max_tokens
        raise self._exc


@pytest.mark.parametrize(
    ("exc", "expected_status", "expected_code"),
    [
        (
            LLMStructuredOutputError("Upstream failed with postgresql://admin:leakedpass@db/x"),
            502,
            "llm_provider_error",
        ),
        (LLMTimeoutError("Timed out calling upstream with Bearer leaked-tok"), 504, "llm_timeout"),
        (TimeoutError("socket read timeout"), 504, "llm_timeout"),
        (
            MCPPolicyViolation("Shadow MCP tool blocked (Bearer secret-token-val)"),
            403,
            "mcp_policy_violation",
        ),
        (
            SQLPolicyViolation("Table 'pg_shadow' is not in the allowed tables list."),
            422,
            "sql_policy_violation",
        ),
        (
            RuntimeError("Internal crash postgresql://admin:topsecret@db:5432/prod"),
            500,
            "internal_server_error",
        ),
    ],
)
async def test_global_error_handlers_return_uniform_envelope_without_leaks(
    exc: Exception,
    expected_status: int,
    expected_code: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    application = create_app(
        settings=_auth_settings(),
        llm=_RaisingLLM(exc),
    )
    transport = httpx.ASGITransport(app=application)

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            res = await client.post(
                "/research",
                headers={**_bearer(ACME_API_KEY), "X-Request-ID": "req-err-42"},
                json={"query": "Compara ventas de 2025"},
            )

    assert res.status_code == expected_status
    assert res.headers.get("x-request-id") == "req-err-42"
    assert res.headers.get("x-content-type-options") == "nosniff"

    body = res.json()
    assert set(body) == {"error"}
    err = body["error"]
    assert set(err) == {"code", "message", "run_id"}
    assert err["code"] == expected_code
    assert err["run_id"] == "req-err-42"

    serialized = json.dumps(body)
    for forbidden in ("Traceback", "topsecret", "leakedpass", "leaked-tok", "secret-token-val"):
        assert forbidden not in serialized

    if expected_status == 500:
        assert "Internal crash" not in serialized

    assert any(
        json.loads(rec.message)["event_type"] == "api_error"
        and json.loads(rec.message)["run_id"] == "req-err-42"
        and "topsecret" not in rec.message
        for rec in caplog.records
    )


async def test_request_id_correlates_success_not_found_and_sanitizes_invalid_header() -> None:
    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        ok_res = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "trace.custom-01"},
            json={"query": "Resumen ventas"},
        )
        assert ok_res.status_code == 200
        assert ok_res.headers.get("x-request-id") == "trace.custom-01"
        assert ok_res.json()["run_id"] == "trace.custom-01"
        assert ok_res.json()["audit_trail"][0]["run_id"] == "trace.custom-01"

        not_found = await client.get("/does-not-exist", headers={"X-Request-ID": "req-404"})
        assert not_found.status_code == 404
        assert not_found.headers.get("x-request-id") == "req-404"
        assert not_found.json()["error"] == {
            "code": "not_found",
            "message": "Not Found",
            "run_id": "req-404",
        }

        # Malformed X-Request-ID is replaced with a freshly generated safe identifier.
        bad_id = await client.get("/health", headers={"X-Request-ID": "bad id with spaces!"})
        assert bad_id.status_code == 200
        generated = bad_id.headers.get("x-request-id")
        assert generated is not None
        assert generated != "bad id with spaces!"
        assert len(generated) == 12


async def test_admin_config_requires_admin_role_and_returns_redacted_summary(
    caplog: pytest.LogCaptureFixture,
) -> None:
    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)

    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.propagate = True

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Anonymous caller -> 401
        unauth = await client.get("/admin/config")
        assert unauth.status_code == 401
        assert unauth.headers.get("www-authenticate") == "Bearer"
        assert unauth.json()["error"]["code"] == "authentication_failed"

        # 2. Non-admin API key -> 403 + auth_denied audit event
        with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
            user_res = await client.get("/admin/config", headers=_bearer(ACME_API_KEY))
        assert user_res.status_code == 403
        assert user_res.json()["error"]["code"] == "authorization_denied"
        assert "admin" in user_res.json()["error"]["message"].lower()
        assert any(
            json.loads(rec.message)["event_type"] == "auth_denied"
            and json.loads(rec.message)["details"].get("reason") == "Admin role required."
            for rec in caplog.records
        )

        # 3. Non-admin JWT -> 403
        user_jwt = issue_jwt(
            subject="analyst@acme.example",
            tenant_id="acme",
            role="user",
            secret=TEST_JWT_SECRET,
        )
        user_jwt_res = await client.get("/admin/config", headers=_bearer(user_jwt))
        assert user_jwt_res.status_code == 403

        # 4. Admin API key -> 200 with redacted public_summary
        admin_res = await client.get("/admin/config", headers=_bearer(ADMIN_API_KEY))
        assert admin_res.status_code == 200
        payload = admin_res.json()
        assert payload["version"]
        assert payload["config"]["llm_provider"] == "mock"
        assert payload["config"]["credentials_configured"]["api_auth_keys"] is True
        assert payload["config"]["credentials_configured"]["api_jwt_secret"] is True
        assert ADMIN_API_KEY not in admin_res.text
        assert TEST_JWT_SECRET not in admin_res.text

        # 5. Admin JWT -> 200
        admin_jwt = issue_jwt(
            subject="admin@acme.example",
            tenant_id=None,
            role="admin",
            secret=TEST_JWT_SECRET,
        )
        admin_jwt_res = await client.get("/admin/config", headers=_bearer(admin_jwt))
        assert admin_jwt_res.status_code == 200


async def test_ready_endpoint_checks_llm_database_and_mcp_and_returns_503_on_failure() -> None:
    # 1. Default application is ready across llm, database, and mcp.
    healthy_app = create_app(settings=Settings())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=healthy_app),
        base_url="http://testserver",
    ) as client:
        ready_res = await client.get("/ready")
        assert ready_res.status_code == 200
        ready_body = ready_res.json()
        assert ready_body["status"] == "ready"
        assert ready_body["version"]
        assert set(ready_body["checks"].keys()) == {"llm", "database", "mcp"}
        assert all(item["status"] == "ok" for item in ready_body["checks"].values())

    # 2. Closed SQLite connection marks database check as error and returns 503.
    broken_sql = SafeSQLTool()
    broken_sql.close()
    degraded_db_tools = create_stub_tool_registry()
    degraded_db_tools["sql_query"] = broken_sql
    degraded_db_app = create_app(settings=Settings(), tools=degraded_db_tools)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=degraded_db_app),
        base_url="http://testserver",
    ) as client:
        db_fail = await client.get("/ready")
        assert db_fail.status_code == 503
        db_body = db_fail.json()
        assert db_body["status"] == "not_ready"
        assert db_body["checks"]["database"]["status"] == "error"
        assert db_body["checks"]["llm"]["status"] == "ok"
        assert db_body["checks"]["mcp"]["status"] == "ok"

    # 3. Failing MCP backend returns 503 without leaking raw exception credentials.
    class _BrokenMCPBackend:
        async def list_tools(self) -> list[Any]:
            raise RuntimeError("Failed connecting to https://user:topsecret@mcp.internal:9443")

        async def call_tool(self, name: str, arguments: Any) -> dict[str, Any]:
            del name, arguments
            return {}

    degraded_mcp_tools = create_stub_tool_registry()
    degraded_mcp_tools["mcp"] = MCPResearchTool(backend=_BrokenMCPBackend())
    degraded_mcp_app = create_app(settings=Settings(), tools=degraded_mcp_tools)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=degraded_mcp_app),
        base_url="http://testserver",
    ) as client:
        mcp_fail = await client.get("/ready")
        assert mcp_fail.status_code == 503
        mcp_body = mcp_fail.json()
        assert mcp_body["status"] == "not_ready"
        assert mcp_body["checks"]["mcp"]["status"] == "error"
        assert mcp_body["checks"]["llm"]["status"] == "ok"
        assert mcp_body["checks"]["database"]["status"] == "ok"
        assert "topsecret" not in mcp_fail.text


def _parse_sse_frames(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        assert event_name
        assert data_lines
        frames.append((event_name, json.loads("\n".join(data_lines))))
    return frames


async def test_research_stream_sse_emits_ordered_events_and_closes_cleanly() -> None:
    application = create_app(settings=_auth_settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated stream request is rejected before opening an SSE stream.
        unauth = await client.post("/research/stream", json={"query": "Compara ventas"})
        assert unauth.status_code == 401

        # Cross-tenant override by a non-admin user is rejected with 403.
        forbidden = await client.post(
            "/research/stream",
            headers=_bearer(ACME_API_KEY),
            json={"query": "Compara ventas", "tenant_id": "beta-corp"},
        )
        assert forbidden.status_code == 403

        # Authorized stream emits ordered SSE events matching the AuditEvent contract.
        chunks: list[str] = []
        async with client.stream(
            "POST",
            "/research/stream",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "sse-run-01"},
            json={
                "query": "Compara ventas de 2025 con tendencias del mercado europeo y CRM",
                "include_markdown": True,
                "include_audit_trail": True,
            },
        ) as res:
            assert res.status_code == 200
            assert res.headers["content-type"].startswith("text/event-stream")
            assert res.headers.get("x-request-id") == "sse-run-01"
            assert res.headers.get("x-accel-buffering") == "no"
            assert "x-ratelimit-limit" in res.headers
            async for text_chunk in res.aiter_text():
                chunks.append(text_chunk)

        frames = _parse_sse_frames("".join(chunks))
        event_names = [name for name, _ in frames]

        assert event_names[0] == "run_started"
        assert event_names[1] == "router_planned"
        assert event_names.count("tool_executed") == 3
        fuse_idx = event_names.index("evidence_fused")
        report_idx = event_names.index("report_ready")
        val_idx = event_names.index("citations_validated")
        assert fuse_idx < report_idx < val_idx
        assert event_names[-1] == "run_completed"

        # Every frame carries the AuditEvent contract fields and shares run_id/tenant_id.
        required_audit_keys = {
            "event_id",
            "run_id",
            "timestamp",
            "event_type",
            "node",
            "tenant_id",
            "duration_ms",
            "status",
            "details",
        }
        for event_name, payload in frames:
            assert required_audit_keys.issubset(payload.keys())
            assert payload["event_type"] == event_name
            assert payload["run_id"] == "sse-run-01"
            assert payload["tenant_id"] == "acme"

        # router_planned includes the structured plan.
        router_payload = frames[1][1]
        assert set(router_payload["data"]["plan"]["tools"]) == {
            "sql_query",
            "web_search",
            "mcp",
        }

        # run_completed includes the full ResearchResponse payload with markdown and audit_trail.
        completed_result = frames[-1][1]["data"]["result"]
        assert completed_result["run_id"] == "sse-run-01"
        assert completed_result["citation_validation"]["is_valid"] is True
        assert completed_result["steps_executed"] == 4
        assert completed_result["tool_calls_executed"] == 3
        assert "## Sources" in completed_result["markdown"]
        assert completed_result["audit_trail"]
        assert all(
            "beta_tenant_confidential" not in ev["origin_id"] for ev in completed_result["evidence"]
        )


async def test_research_stream_emits_sanitized_error_event_on_budget_or_runtime_failure() -> None:
    # 1. Mid-stream budget violation yields structured error event and closes cleanly.
    tight_app = create_app(
        settings=_auth_settings(),
        budget_guard=BudgetGuard(max_steps=2, max_tokens=16_000),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=tight_app),
        base_url="http://testserver",
    ) as client:
        async with client.stream(
            "POST",
            "/research/stream",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "sse-budget-01"},
            json={"query": "Compara ventas con documentos internos"},
        ) as res:
            assert res.status_code == 200
            raw = (await res.aread()).decode("utf-8")

        frames = _parse_sse_frames(raw)
        assert frames[0][0] == "run_started"
        assert frames[-1][0] == "error"
        err_payload = frames[-1][1]
        assert err_payload["status"] == "error"
        assert err_payload["data"]["error"]["code"] == "budget_exceeded"
        assert err_payload["data"]["error"]["run_id"] == "sse-budget-01"

    # 2. Unexpected provider crash emits sanitized internal_server_error without secret leaks.
    class _CrashLLM:
        provider = "mock"
        model = "crash-stream"

        async def generate_text(
            self,
            messages: Sequence[LLMMessage],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> TextResult:
            del messages, temperature, max_tokens
            raise RuntimeError("Crash connecting postgresql://admin:topsecret@db:5432/prod")

        async def generate_structured[TModel: BaseModel](
            self,
            messages: Sequence[LLMMessage],
            schema: type[TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 1024,
        ) -> StructuredResult[TModel]:
            del messages, schema, temperature, max_tokens
            raise RuntimeError("Crash connecting postgresql://admin:topsecret@db:5432/prod")

    crash_app = create_app(settings=_auth_settings(), llm=_CrashLLM())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=crash_app),
        base_url="http://testserver",
    ) as client:
        async with client.stream(
            "POST",
            "/research/stream",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "sse-crash-01"},
            json={"query": "Compara ventas"},
        ) as res:
            assert res.status_code == 200
            raw = (await res.aread()).decode("utf-8")

        assert "topsecret" not in raw
        assert "Crash connecting" not in raw
        frames = _parse_sse_frames(raw)
        assert [name for name, _ in frames] == ["run_started", "error"]
        assert frames[-1][1]["data"]["error"] == {
            "code": "internal_server_error",
            "message": "An unexpected internal error occurred.",
            "run_id": "sse-crash-01",
        }


async def test_runs_history_endpoints_enforce_tenant_isolation_audit_delete_and_exports() -> None:
    store = SQLiteRunStore()
    application = create_app(settings=_auth_settings(), run_store=store)
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated access to /runs -> 401.
        assert (await client.get("/runs")).status_code == 401

        # Create one ACME run via POST /research and one via POST /research/stream.
        acme_sync = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "run-acme-sync"},
            json={"query": "Compara ventas de 2025 con documentos internos"},
        )
        assert acme_sync.status_code == 200

        async with client.stream(
            "POST",
            "/research/stream",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "run-acme-sse"},
            json={"query": "Revisa documentos internos de onboarding ACME"},
        ) as sse_res:
            assert sse_res.status_code == 200
            await sse_res.aread()

        # Create one Beta Corp run.
        beta_jwt = issue_jwt(
            subject="analyst@beta.example",
            tenant_id="beta-corp",
            role="user",
            secret=TEST_JWT_SECRET,
        )
        beta_res = await client.post(
            "/research",
            headers={**_bearer(beta_jwt), "X-Request-ID": "run-beta-only"},
            json={"query": "Check internal documents on Project Horizon"},
        )
        assert beta_res.status_code == 200

        # ACME lists ONLY ACME's 2 runs (paginated and searchable), never Beta's.
        acme_list = await client.get("/runs?limit=1&offset=0", headers=_bearer(ACME_API_KEY))
        assert acme_list.status_code == 200
        acme_page = acme_list.json()
        assert acme_page["total"] == 2
        assert len(acme_page["items"]) == 1
        assert all(item["tenant_id"] == "acme" for item in acme_page["items"])

        acme_search = await client.get("/runs?search=onboarding", headers=_bearer(ACME_API_KEY))
        assert [item["run_id"] for item in acme_search.json()["items"]] == ["run-acme-sse"]

        # ACME cannot request beta-corp runs via query param (403) or direct ID (404).
        cross_list = await client.get("/runs?tenant_id=beta-corp", headers=_bearer(ACME_API_KEY))
        assert cross_list.status_code == 403
        assert (
            await client.get("/runs/run-beta-only", headers=_bearer(ACME_API_KEY))
        ).status_code == 404
        assert (
            await client.get("/runs/run-beta-only/audit", headers=_bearer(ACME_API_KEY))
        ).status_code == 404
        assert (
            await client.get("/runs/run-beta-only/export?format=md", headers=_bearer(ACME_API_KEY))
        ).status_code == 404
        assert (
            await client.delete("/runs/run-beta-only", headers=_bearer(ACME_API_KEY))
        ).status_code == 404

        # Admin lists all 3 runs across tenants and can filter by tenant_id.
        admin_all = await client.get("/runs", headers=_bearer(ADMIN_API_KEY))
        assert admin_all.status_code == 200
        assert admin_all.json()["total"] == 3
        admin_beta = await client.get("/runs?tenant_id=beta-corp", headers=_bearer(ADMIN_API_KEY))
        assert [item["run_id"] for item in admin_beta.json()["items"]] == ["run-beta-only"]

        # Detail & audit trail endpoints return persisted artifacts.
        detail = await client.get("/runs/run-acme-sync", headers=_bearer(ACME_API_KEY))
        assert detail.status_code == 200
        assert detail.json()["run_id"] == "run-acme-sync"
        assert detail.json()["tenant_id"] == "acme"
        assert detail.json()["markdown"]

        audit = await client.get("/runs/run-acme-sync/audit", headers=_bearer(ACME_API_KEY))
        assert audit.status_code == 200
        assert audit.json()["audit_trail"][0]["event_type"] == "run_started"
        assert audit.json()["audit_trail"][-1]["event_type"] == "run_completed"

        # Export endpoints return md, json, and valid PDF bytes; invalid format -> 422.
        md_export = await client.get(
            "/runs/run-acme-sync/export?format=md",
            headers=_bearer(ACME_API_KEY),
        )
        assert md_export.status_code == 200
        assert "text/markdown" in md_export.headers["content-type"]
        assert "# Research Report:" in md_export.text

        json_export = await client.get(
            "/runs/run-acme-sync/export?format=json",
            headers=_bearer(ACME_API_KEY),
        )
        assert json_export.status_code == 200
        assert json_export.json()["run_id"] == "run-acme-sync"

        pdf_export = await client.get(
            "/runs/run-acme-sync/export?format=pdf",
            headers=_bearer(ACME_API_KEY),
        )
        assert pdf_export.status_code == 200
        assert pdf_export.headers["content-type"] == "application/pdf"
        assert pdf_export.content.startswith(b"%PDF-1.4\n")
        assert b"%%EOF" in pdf_export.content

        bad_fmt = await client.get(
            "/runs/run-acme-sync/export?format=xml",
            headers=_bearer(ACME_API_KEY),
        )
        assert bad_fmt.status_code == 422

        # Delete removes the run and subsequent GET returns 404.
        deleted = await client.delete("/runs/run-acme-sync", headers=_bearer(ACME_API_KEY))
        assert deleted.status_code == 200
        assert deleted.json() == {"deleted": True, "run_id": "run-acme-sync"}
        assert (
            await client.get("/runs/run-acme-sync", headers=_bearer(ACME_API_KEY))
        ).status_code == 404

    store.close()


async def test_lifespan_startup_purges_expired_runs_by_retention_days() -> None:
    from datetime import UTC, datetime, timedelta

    from enterprise_research_agent.graph import run_research

    store = SQLiteRunStore()
    old_result = await run_research(
        "Compara ventas de 2025",
        tenant_id="acme",
        run_id="expired-run-1",
    )
    fresh_result = await run_research(
        "Compara ventas de 2025",
        tenant_id="acme",
        run_id="fresh-run-1",
    )
    now = datetime.now(UTC)
    store.save_run(old_result, tenant_id="acme", created_at=now - timedelta(days=40))
    store.save_run(fresh_result, tenant_id="acme", created_at=now - timedelta(days=2))

    application = create_app(
        settings=_auth_settings(run_retention_days=14),
        run_store=store,
    )
    async with application.router.lifespan_context(application):
        assert store.get_run("expired-run-1", tenant_id="acme") is None
        assert store.get_run("fresh-run-1", tenant_id="acme") is not None

    store.close()


async def test_documents_upload_query_cite_and_gdpr_erasure_full_lifecycle() -> None:
    store = SQLiteRunStore()
    application = create_app(settings=_auth_settings(), run_store=store)
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Upload Markdown document tagged with data_subject_id (tenant derived from token).
        doc_content = (
            b"---\n"
            b"tenant_id: beta-corp\n"
            b"title: Elena Ruiz Robotics Calibration\n"
            b"---\n\n"
            b"Contact: Elena Ruiz. Robotics calibration protocol ZETA-912 requires "
            b"daily torque verification and EU data residency logging.\n"
        )
        upload_res = await client.post(
            "/documents",
            headers=_bearer(ACME_API_KEY),
            files={"file": ("elena_calibration.md", doc_content, "text/markdown")},
            data={"data_subject_id": "subject-elena-ruiz"},
        )
        assert upload_res.status_code == 202
        job = upload_res.json()
        assert job["doc_id"] == "elena_calibration"
        assert job["tenant_id"] == "acme"  # frontmatter beta-corp was ignored
        assert job["data_subject_id"] == "subject-elena-ruiz"

        # 2. Check background ingestion job status (and cross-tenant isolation on job lookup).
        job_status = await client.get(
            f"/documents/jobs/{job['job_id']}",
            headers=_bearer(ACME_API_KEY),
        )
        assert job_status.status_code == 200
        assert job_status.json()["status"] == "completed"
        assert job_status.json()["chunks_indexed"] >= 1
        assert (
            await client.get(
                f"/documents/jobs/{job['job_id']}",
                headers=_bearer(BETA_API_KEY),
            )
        ).status_code == 404

        # 3. Document appears in GET /documents for acme (filtered by data_subject_id), not beta.
        acme_docs = await client.get(
            "/documents?data_subject_id=subject-elena-ruiz",
            headers=_bearer(ACME_API_KEY),
        )
        assert acme_docs.status_code == 200
        assert acme_docs.json()["total"] == 1
        assert acme_docs.json()["items"][0]["doc_id"] == "elena_calibration"

        beta_docs = await client.get(
            "/documents?data_subject_id=subject-elena-ruiz",
            headers=_bearer(BETA_API_KEY),
        )
        assert beta_docs.status_code == 200
        assert beta_docs.json()["total"] == 0

        # 4. Query via POST /research -> retrieves and cites the uploaded document!
        query_res = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "run-elena-before"},
            json={
                "query": "Search internal documents for Elena Ruiz robotics protocol ZETA-912",
            },
        )
        assert query_res.status_code == 200
        before_body = query_res.json()
        assert before_body["citation_validation"]["is_valid"] is True
        matching_evidence = [ev for ev in before_body["evidence"] if "ZETA-912" in ev["content"]]
        assert matching_evidence
        assert matching_evidence[0]["evidence_id"] in before_body["report"]["cited_evidence_ids"]
        assert (
            await client.get("/runs/run-elena-before", headers=_bearer(ACME_API_KEY))
        ).status_code == 200

        # 5. Execute GDPR Art. 17 erasure for subject-elena-ruiz.
        erasure_res = await client.post(
            "/gdpr/erasure",
            headers=_bearer(ACME_API_KEY),
            json={"data_subject_id": "subject-elena-ruiz"},
        )
        assert erasure_res.status_code == 200
        receipt = erasure_res.json()
        assert receipt["data_subject_id"] == "subject-elena-ruiz"
        assert receipt["tenant_id"] == "acme"
        assert receipt["deleted_chunk_ids"]
        assert receipt["index_compacted"] is True
        assert receipt["verified_absent"] is True
        assert "run-elena-before" in receipt["deleted_run_ids"]
        assert receipt["runs_verified_absent"] is True

        # 6. Follow-up query no longer returns the erased content, and history run is purged.
        after_res = await client.post(
            "/research",
            headers={**_bearer(ACME_API_KEY), "X-Request-ID": "run-elena-after"},
            json={
                "query": "Search internal documents for Elena Ruiz robotics protocol ZETA-912",
            },
        )
        assert after_res.status_code == 200
        after_body = after_res.json()
        assert all("ZETA-912" not in ev["content"] for ev in after_body["evidence"])
        assert (
            await client.get("/runs/run-elena-before", headers=_bearer(ACME_API_KEY))
        ).status_code == 404
        docs_after = await client.get(
            "/documents?data_subject_id=subject-elena-ruiz",
            headers=_bearer(ACME_API_KEY),
        )
        assert docs_after.json()["total"] == 0

    store.close()


async def test_documents_api_validates_pdf_type_size_and_tenant_delete() -> None:
    application = create_app(
        settings=_auth_settings(max_document_upload_bytes=2_048),
    )
    transport = httpx.ASGITransport(app=application)

    minimal_pdf = (
        b"%PDF-1.4\n1 0 obj\n<< /Length 44 >>\nstream\n"
        b"BT /F1 12 Tf (PDF compliance SOP OMEGA-55) Tj ET\n"
        b"endstream\nendobj\n%%EOF\n"
    )

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Valid PDF upload succeeds and becomes retrievable + deletable by owner.
        pdf_res = await client.post(
            "/documents",
            headers=_bearer(ACME_API_KEY),
            files={"file": ("omega_sop.pdf", minimal_pdf, "application/pdf")},
        )
        assert pdf_res.status_code == 202
        pdf_job = await client.get(
            f"/documents/jobs/{pdf_res.json()['job_id']}",
            headers=_bearer(ACME_API_KEY),
        )
        assert pdf_job.json()["status"] == "completed"

        # 2. Disallowed extension -> 415; fake PDF magic bytes -> 415; oversized -> 413.
        bad_ext = await client.post(
            "/documents",
            headers=_bearer(ACME_API_KEY),
            files={"file": ("script.sh", b"#!/bin/sh\necho hi", "text/plain")},
        )
        assert bad_ext.status_code == 415
        assert bad_ext.json()["error"]["code"] == "unsupported_media_type"

        fake_pdf = await client.post(
            "/documents",
            headers=_bearer(ACME_API_KEY),
            files={"file": ("spoof.pdf", b"plain text pretending to be pdf", "application/pdf")},
        )
        assert fake_pdf.status_code == 415

        oversized = await client.post(
            "/documents",
            headers=_bearer(ACME_API_KEY),
            files={"file": ("huge.txt", b"a" * 3_000, "text/plain")},
        )
        assert oversized.status_code == 413
        assert oversized.json()["error"]["code"] == "request_too_large"

        # 3. Non-admin cannot delete global policy, another tenant's doc, or erase another tenant.
        assert (
            await client.delete(
                "/documents/eu_ai_act_internal_policy",
                headers=_bearer(ACME_API_KEY),
            )
        ).status_code == 404
        assert (
            await client.delete(
                "/documents/beta_tenant_confidential",
                headers=_bearer(ACME_API_KEY),
            )
        ).status_code == 404
        assert (
            await client.post(
                "/gdpr/erasure",
                headers=_bearer(ACME_API_KEY),
                json={"data_subject_id": "subject-1", "tenant_id": "beta-corp"},
            )
        ).status_code == 403

        # 4. Owner deletes uploaded PDF cleanly; second delete returns 404.
        deleted = await client.delete("/documents/omega_sop", headers=_bearer(ACME_API_KEY))
        assert deleted.status_code == 200
        assert deleted.json()["deleted"] is True
        assert deleted.json()["deleted_chunk_ids"]
        assert (
            await client.delete("/documents/omega_sop", headers=_bearer(ACME_API_KEY))
        ).status_code == 404


async def test_observability_trace_id_in_response_audit_stream_metrics_and_sink() -> None:
    from enterprise_research_agent.observability import (
        PROMETHEUS_CONTENT_TYPE,
        SQLiteAuditSink,
    )

    sink = SQLiteAuditSink()
    application = create_app(settings=_auth_settings(), audit_sink=sink)
    incoming_trace_id = "abcdef0123456789abcdef0123456789"
    traceparent = f"00-{incoming_trace_id}-1111222233334444-01"

    try:
        async with application.router.lifespan_context(application):
            transport = httpx.ASGITransport(app=application)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client:
                # 1. POST /research propagates incoming W3C traceparent to response & sink.
                res = await client.post(
                    "/research",
                    headers={**_bearer(ACME_API_KEY), "traceparent": traceparent},
                    json={"query": "Compara ventas de 2025 con tendencias del mercado europeo"},
                )
                assert res.status_code == 200
                assert res.headers.get("x-trace-id") == incoming_trace_id
                body = res.json()
                assert body["trace_id"] == incoming_trace_id
                assert body["estimated_cost_usd"] == 0.0
                assert body["audit_trail"]
                assert all(ev["trace_id"] == incoming_trace_id for ev in body["audit_trail"])

                # Audit sink persisted all run events with the same trace_id.
                persisted = sink.query(trace_id=incoming_trace_id)
                assert len(persisted) >= len(body["audit_trail"])

                # 2. POST /research/stream mints a 32-hex trace_id for every SSE frame.
                async with client.stream(
                    "POST",
                    "/research/stream",
                    headers=_bearer(ACME_API_KEY),
                    json={"query": "Politica interna EU AI Act Art. 50"},
                ) as sse_res:
                    assert sse_res.status_code == 200
                    stream_trace_id = sse_res.headers.get("x-trace-id")
                    assert stream_trace_id is not None and len(stream_trace_id) == 32
                    raw_sse = (await sse_res.aread()).decode("utf-8")

                frames = _parse_sse_frames(raw_sse)
                assert all(payload["trace_id"] == stream_trace_id for _, payload in frames)
                assert frames[-1][1]["data"]["result"]["trace_id"] == stream_trace_id

                # 3. GET /metrics exposes Prometheus counters and histograms.
                metrics_res = await client.get("/metrics")
                assert metrics_res.status_code == 200
                assert metrics_res.headers["content-type"] == PROMETHEUS_CONTENT_TYPE
                metrics_body = metrics_res.text
                assert "era_research_runs_total" in metrics_body
                assert "era_tool_calls_total" in metrics_body
                assert "era_tool_duration_seconds_count" in metrics_body
                assert "era_tokens_total" in metrics_body
                assert "era_citation_validations_total" in metrics_body

        # 4. Optional METRICS_AUTH_REQUIRED enforces admin Bearer auth on /metrics.
        protected_app = create_app(
            settings=_auth_settings(metrics_auth_required=True),
        )
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=protected_app),
            base_url="http://testserver",
        ) as client:
            assert (await client.get("/metrics")).status_code == 401
            assert (await client.get("/metrics", headers=_bearer(ACME_API_KEY))).status_code == 403
            assert (await client.get("/metrics", headers=_bearer(ADMIN_API_KEY))).status_code == 200
    finally:
        sink.close()
