"""Unit tests for SQLite/Postgres run history persistence, retention, GDPR erasure, and PDF."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph import ResearchRunResult
from enterprise_research_agent.observability import AuditEvent
from enterprise_research_agent.schemas import (
    Citation,
    Evidence,
    LLMUsage,
    ResearchPlan,
    ResearchReport,
)
from enterprise_research_agent.services import CitationValidationResult
from enterprise_research_agent.storage import (
    PostgresRunStore,
    SQLiteRunStore,
    create_run_store,
    render_run_pdf,
)


def _sample_run(
    run_id: str,
    *,
    query: str = "Compare 2025 regional sales",
    tenant_id: str | None = "acme",
    data_subject_id: str | None = None,
) -> ResearchRunResult:
    evidence = [
        Evidence(
            evidence_id="E1",
            source_type="rag",
            title="Onboarding Memo",
            content="Sales grew 18% YoY in the North region.",
            origin_id="doc:memo#chunk-0",
            trust_level="internal_unverified",
            tenant_id=tenant_id,
            data_subject_id=data_subject_id,
        )
    ]
    report = ResearchReport(
        query=query,
        executive_summary="North region grew 18% YoY [E1].",
        key_findings=[Citation(evidence_id="E1", claim="North grew 18% YoY.")],
        analysis="Confirmed by internal memo [E1].",
        limitations=["Sample run fixture."],
    )
    return ResearchRunResult(
        run_id=run_id,
        query=query,
        plan=ResearchPlan(query=query, tools=["rag"], reasoning="Use internal docs."),
        evidence=evidence,
        report=report,
        citation_validation=CitationValidationResult(is_valid=True, valid_cited_ids=["E1"]),
        usage=[LLMUsage(input_tokens=150, output_tokens=50, provider="mock", model="mock-v1")],
        steps_executed=4,
        tool_calls_executed=1,
        total_duration_ms=12.4,
        audit_trail=[
            AuditEvent(
                run_id=run_id,
                event_type="run_started",
                node="orchestrator",
                tenant_id=tenant_id,
            ),
            AuditEvent(
                run_id=run_id,
                event_type="run_completed",
                node="orchestrator",
                tenant_id=tenant_id,
            ),
        ],
    )


def test_sqlite_run_store_persists_isolates_tenants_and_paginates(tmp_path: Path) -> None:
    db_file = tmp_path / "runs.db"
    store = SQLiteRunStore(db_path=db_file)
    base_time = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)

    store.save_run(
        _sample_run("run-acme-1", query="ACME Q4 sales", tenant_id="acme"),
        tenant_id="acme",
        created_at=base_time,
    )
    store.save_run(
        _sample_run("run-acme-2", query="ACME GDPR onboarding", tenant_id="acme"),
        tenant_id="acme",
        created_at=base_time + timedelta(hours=1),
    )
    store.save_run(
        _sample_run("run-beta-1", query="Beta Project Horizon", tenant_id="beta-corp"),
        tenant_id="beta-corp",
        created_at=base_time + timedelta(hours=2),
    )
    store.close()

    # Re-open from disk to prove durability across restarts.
    reopened = SQLiteRunStore(db_path=db_file)
    try:
        acme_page = reopened.list_runs(tenant_id="acme", limit=1, offset=0)
        assert acme_page.total == 2
        assert len(acme_page.items) == 1
        assert acme_page.items[0].run_id == "run-acme-2"

        acme_second_page = reopened.list_runs(tenant_id="acme", limit=1, offset=1)
        assert [item.run_id for item in acme_second_page.items] == ["run-acme-1"]

        search_page = reopened.list_runs(tenant_id="acme", search="gdpr")
        assert [item.run_id for item in search_page.items] == ["run-acme-2"]

        # Strict cross-tenant isolation: acme cannot see or delete beta-corp runs.
        assert reopened.get_run("run-beta-1", tenant_id="acme") is None
        assert reopened.delete_run("run-beta-1", tenant_id="acme") is False

        # Admin sees all tenants when include_all_tenants=True.
        admin_page = reopened.list_runs(include_all_tenants=True)
        assert admin_page.total == 3
        assert reopened.get_run("run-beta-1", include_all_tenants=True) is not None

        # Owner can delete own run.
        assert reopened.delete_run("run-acme-1", tenant_id="acme") is True
        assert reopened.get_run("run-acme-1", tenant_id="acme") is None
    finally:
        reopened.close()


def test_sqlite_run_store_retention_purge_and_gdpr_erasure() -> None:
    store = SQLiteRunStore()
    now = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)

    store.save_run(
        _sample_run("run-old", tenant_id="acme"),
        tenant_id="acme",
        created_at=now - timedelta(days=45),
    )
    store.save_run(
        _sample_run("run-recent-maria", tenant_id="acme", data_subject_id="subject-maria-garcia"),
        tenant_id="acme",
        created_at=now - timedelta(days=5),
    )
    store.save_run(
        _sample_run("run-recent-other", tenant_id="acme", data_subject_id="subject-other"),
        tenant_id="acme",
        created_at=now - timedelta(days=2),
    )
    store.save_run(
        _sample_run(
            "run-beta-maria",
            tenant_id="beta-corp",
            data_subject_id="subject-maria-garcia",
        ),
        tenant_id="beta-corp",
        created_at=now - timedelta(days=1),
    )

    # Retention sweep removes only runs older than 30 days.
    purged = store.purge_expired(retention_days=30, now=now)
    assert purged == 1
    assert store.get_run("run-old", tenant_id="acme") is None
    assert store.get_run("run-recent-maria", tenant_id="acme") is not None

    with pytest.raises(ValueError, match="positive"):
        store.purge_expired(retention_days=0, now=now)

    # GDPR Art. 17 erasure scoped to acme removes only acme's runs referencing Maria Garcia.
    receipt = store.erase_by_data_subject("subject-maria-garcia", tenant_id="acme")
    assert receipt.deleted_run_ids == ["run-recent-maria"]
    assert receipt.verified_absent is True
    assert store.get_run("run-recent-maria", tenant_id="acme") is None
    assert store.get_run("run-recent-other", tenant_id="acme") is not None
    assert store.get_run("run-beta-maria", tenant_id="beta-corp") is not None

    store.close()


def test_render_run_pdf_produces_valid_pdf_and_factory_selects_backend(tmp_path: Path) -> None:
    store = SQLiteRunStore()
    record = store.save_run(_sample_run("run-pdf-1", tenant_id="acme"), tenant_id="acme")
    pdf_bytes = render_run_pdf(record)
    assert pdf_bytes.startswith(b"%PDF-1.4\n")
    assert b"%%EOF" in pdf_bytes
    assert b"Enterprise Research Report - run-pdf-1" in pdf_bytes
    assert b"EU AI Act Art. 50" in pdf_bytes
    store.close()

    sqlite_settings = Settings(run_store_sqlite_path=str(tmp_path / "factory.db"))
    sqlite_store = create_run_store(sqlite_settings)
    assert isinstance(sqlite_store, SQLiteRunStore)
    sqlite_store.close()

    pg_settings = Settings(database_url=SecretStr("postgresql://u:p@localhost:5432/db"))
    pg_store = create_run_store(pg_settings)
    assert isinstance(pg_store, PostgresRunStore)
    pg_store.close()


def test_postgres_run_store_executes_expected_sql_against_mock_connection() -> None:
    executed_sql: list[str] = []

    class _FakeCursor:
        def __init__(self) -> None:
            self.rowcount = 1
            self._rows: list[tuple[Any, ...]] = []

        def __enter__(self) -> "_FakeCursor":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
            del params
            executed_sql.append(sql)
            normalized = " ".join(sql.lower().split())
            if normalized.startswith("select count(*)"):
                self._rows = [(0,)]
            elif "returning run_id" in normalized:
                self._rows = [("pg-run-1",)]
            else:
                self._rows = []

        def fetchone(self) -> tuple[Any, ...] | None:
            return self._rows[0] if self._rows else None

        def fetchall(self) -> list[tuple[Any, ...]]:
            return list(self._rows)

    class _FakeConn:
        def __init__(self) -> None:
            self.commits = 0

        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def commit(self) -> None:
            self.commits += 1

    conn = _FakeConn()
    pg_store = PostgresRunStore(connection=conn)
    pg_store.save_run(
        _sample_run("pg-run-1", tenant_id="acme", data_subject_id="sub-1"),
        tenant_id="acme",
    )
    page = pg_store.list_runs(tenant_id="acme", search="sales")
    assert page.total == 0
    assert pg_store.get_run("pg-run-1", tenant_id="acme") is None
    assert pg_store.delete_run("pg-run-1", tenant_id="acme") is True
    assert pg_store.purge_expired(retention_days=14) == 1
    receipt = pg_store.erase_by_data_subject("sub-1", tenant_id="acme")
    assert receipt.deleted_run_ids == ["pg-run-1"]
    assert receipt.verified_absent is True
    assert any("CREATE TABLE IF NOT EXISTS research_runs" in sql for sql in executed_sql)
    assert conn.commits >= 4
