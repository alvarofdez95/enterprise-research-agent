"""Integration tests for the FastAPI HTTP interface (/health, /graph, /research)."""

import importlib
import json
import logging
import sqlite3
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from enterprise_research_agent.api import create_app
from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph import builder as graph_builder_module
from enterprise_research_agent.observability import AUDIT_LOGGER_NAME
from enterprise_research_agent.rag.retriever import RAGRetriever
from enterprise_research_agent.rag.store import InMemoryHybridStore
from enterprise_research_agent.security import BudgetGuard
from enterprise_research_agent.tools import (
    RAGResearchTool,
    SafeSQLTool,
    create_stub_tool_registry,
)

api_app_module = importlib.import_module("enterprise_research_agent.api.app")


async def test_health_and_graph_endpoints_return_redacted_status_and_mermaid() -> None:
    application = create_app(settings=Settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        health_res = await client.get("/health")
        assert health_res.status_code == 200
        health_data = health_res.json()
        assert health_data["status"] == "ok"
        assert health_data["config"]["llm_provider"] == "mock"
        assert "credentials_configured" in health_data["config"]

        graph_res = await client.get("/graph")
        assert graph_res.status_code == 200
        graph_data = graph_res.json()
        assert "router" in graph_data["nodes"]
        assert "execute_tool" in graph_data["nodes"]
        assert "validate_citations" in graph_data["nodes"]
        assert "router" in graph_data["mermaid"]


async def test_research_endpoint_runs_multisource_pipeline_with_tenant_isolation() -> None:
    application = create_app(settings=Settings())
    transport = httpx.ASGITransport(app=application)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        res = await client.post(
            "/research",
            json={
                "query": "Compara ventas de 2025 con tendencias del mercado europeo y CRM",
                "tenant_id": "acme",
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
        assert body["audit_trail"][-1]["event_type"] == "run_completed"
        assert all("beta_tenant_confidential" not in ev["origin_id"] for ev in body["evidence"])


async def test_research_endpoint_returns_429_when_budget_exceeded_and_422_on_blank_query() -> None:
    tight_app = create_app(
        settings=Settings(),
        budget_guard=BudgetGuard(max_steps=2, max_tokens=16_000),
    )
    transport = httpx.ASGITransport(app=tight_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        blank_res = await client.post("/research", json={"query": "   "})
        assert blank_res.status_code == 422

        budget_res = await client.post(
            "/research",
            json={"query": "Compara ventas de 2025 con documentos internos"},
        )
        assert budget_res.status_code == 429
        assert "budget exceeded" in budget_res.json()["detail"].lower()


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

    application = create_app(settings=Settings())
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
                json={
                    "query": "Compara ventas de 2025 con documentos internos",
                    "tenant_id": "acme",
                },
            )
            second_res = await client.post(
                "/research",
                json={
                    "query": "Check internal documents about Project Horizon acquisition",
                    "tenant_id": "beta-corp",
                },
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

    application = create_app(settings=Settings())
    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        g1 = await client.get("/graph")
        g2 = await client.get("/graph")
        r1 = await client.post(
            "/research",
            json={"query": "Resume documentos internos de ventas", "tenant_id": "acme"},
        )
        r2 = await client.post(
            "/research",
            json={"query": "Resume politica interna AI Act", "tenant_id": "acme"},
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
    populated_app = create_app(settings=pg_settings, tools=populated_tools)

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with populated_app.router.lifespan_context(populated_app):
            pass
    assert not caplog.records

    broken_tools = create_stub_tool_registry()
    broken_tools["rag"] = RAGResearchTool(retriever=RAGRetriever(store=_BrokenStore()))
    broken_app = create_app(settings=pg_settings, tools=broken_tools)

    with caplog.at_level(logging.WARNING, logger=AUDIT_LOGGER_NAME):
        async with broken_app.router.lifespan_context(broken_app):
            pass

    assert caplog.records
    logged = json.loads(caplog.records[-1].message)
    assert logged["event_type"] == "rag_store_empty"
    assert logged["status"] == "warning"
    assert "secretpw" not in json.dumps(logged)
