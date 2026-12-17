"""Integration tests for the FastAPI HTTP interface (/health, /graph, /research)."""

import httpx

from enterprise_research_agent.api import create_app
from enterprise_research_agent.config import Settings
from enterprise_research_agent.security import BudgetGuard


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
