"""Unit tests for F6 observability: tracing, Prometheus metrics, pricing, and audit sinks."""

import json
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar

import pytest
from pydantic import BaseModel, SecretStr

from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph.builder import run_research
from enterprise_research_agent.llm.mock import MockLLM
from enterprise_research_agent.observability import (
    AuditEvent,
    MetricsRegistry,
    RotatingFileAuditSink,
    SQLiteAuditSink,
    configure_tracing,
    create_audit_sink,
    current_span_id,
    current_trace_id,
    emit_audit_event,
    estimate_token_cost_usd,
    estimate_usage_cost_usd,
    get_otel_tracer,
    normalize_trace_id,
    parse_model_pricing_json,
    parse_traceparent_header,
    set_audit_sink,
    set_otel_tracer,
    start_node_span,
)
from enterprise_research_agent.schemas.llm import LLMMessage, LLMUsage, StructuredResult

_TModel = TypeVar("_TModel", bound=BaseModel)


def test_pricing_table_parsing_and_cost_estimation() -> None:
    overrides = parse_model_pricing_json(
        json.dumps(
            {
                "custom-enterprise-v1": {"input": 4.0, "output": 12.0},
                "claude-sonnet-4": {"input": 2.5, "output": 10.0},
            }
        )
    )
    assert overrides["custom-enterprise-v1"] == (4.0, 12.0)

    # Mock and Ollama cost $0.0 regardless of token volume.
    assert (
        estimate_token_cost_usd(
            provider="mock",
            model="claude-sonnet-4-6",
            input_tokens=500_000,
            output_tokens=200_000,
        )
        == 0.0
    )
    assert (
        estimate_token_cost_usd(
            provider="ollama",
            model="llama3.2",
            input_tokens=100_000,
            output_tokens=50_000,
        )
        == 0.0
    )

    # Built-in pricing and custom override pricing.
    default_cost = estimate_token_cost_usd(
        provider="anthropic",
        model="claude-sonnet-4-6",
        input_tokens=1_000_000,
        output_tokens=500_000,
    )
    assert default_cost == 10.5

    override_cost = estimate_usage_cost_usd(
        [
            LLMUsage(
                provider="openai",
                model="custom-enterprise-v1",
                input_tokens=500_000,
                output_tokens=250_000,
            )
        ],
        pricing_overrides=overrides,
    )
    assert override_cost == 5.0

    # Validation errors on malformed pricing JSON.
    with pytest.raises(ValueError, match="valid JSON"):
        parse_model_pricing_json("{not json")
    with pytest.raises(ValueError, match="JSON object"):
        parse_model_pricing_json("[]")
    with pytest.raises(ValueError, match="non-negative"):
        parse_model_pricing_json('{"bad-model": {"input": -1, "output": 2}}')
    with pytest.raises(ValueError, match="MODEL_PRICING_JSON"):
        Settings(model_pricing_json="{invalid")


def test_traceparent_parsing_and_otel_span_bridge(monkeypatch: pytest.MonkeyPatch) -> None:
    valid_tid = "4bf92f3577b34da6a3ce929d0e0e4736"
    assert parse_traceparent_header(f"00-{valid_tid}-00f067aa0ba902b7-01") == valid_tid
    assert parse_traceparent_header("00-" + "0" * 32 + "-00f067aa0ba902b7-01") is None
    assert parse_traceparent_header("invalid-header") is None
    assert len(normalize_trace_id("not-valid")) == 32

    recorded_spans: list[tuple[str, dict[str, Any], list[str]]] = []

    class _FakeOtelSpan:
        def __init__(self, name: str) -> None:
            self.name = name
            self.attrs: dict[str, Any] = {}
            self.errors: list[str] = []

        def get_span_context(self) -> Any:
            return SimpleNamespace(trace_id=int(valid_tid, 16))

        def set_attribute(self, key: str, value: Any) -> None:
            self.attrs[key] = value

        def record_exception(self, exc: BaseException) -> None:
            self.errors.append(type(exc).__name__)

    class _FakeOtelTracer:
        @contextmanager
        def start_as_current_span(self, name: str) -> Iterator[_FakeOtelSpan]:
            sp = _FakeOtelSpan(name)
            try:
                yield sp
            finally:
                recorded_spans.append((sp.name, sp.attrs, sp.errors))

    try:
        set_otel_tracer(_FakeOtelTracer())
        assert get_otel_tracer() is not None
        with start_node_span("node.router", attributes={"era.run_id": "r1"}) as span:
            assert span.trace_id == valid_tid
            assert current_trace_id() == valid_tid
            assert current_span_id() == span.span_id
            ev = emit_audit_event(run_id="r1", event_type="router_planned", node="router")
            assert ev.trace_id == valid_tid

        assert current_trace_id() is None
        assert recorded_spans[0][0] == "node.router"
        assert recorded_spans[0][1]["era.trace_id"] == valid_tid

        with pytest.raises(RuntimeError, match="boom"), start_node_span("node.fail"):
            raise RuntimeError("boom")
        assert recorded_spans[1][2] == ["RuntimeError"]

        # configure_tracing handles LangSmith env alignment safely without network calls.
        monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
        monkeypatch.delenv("LANGSMITH_PROJECT", raising=False)
        monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
        info = configure_tracing(
            Settings(
                otel_enabled=False,
                langsmith_tracing=True,
                langsmith_api_key=SecretStr("ls_test_placeholder"),
                langsmith_project="era-test-proj",
            )
        )
        assert info["langsmith_active"] is True
        assert info["otel_active"] is False
    finally:
        set_otel_tracer(None)


def test_prometheus_metrics_registry_renders_valid_exposition_format() -> None:
    registry = MetricsRegistry()
    registry.record_tool_execution(tool="sql_query", duration_ms=15.0, status="ok")
    registry.record_tool_execution(tool="web_search", duration_ms=120.0, status="error")
    registry.record_tokens_and_cost(
        provider="anthropic",
        model="claude-sonnet-4-6",
        input_tokens=1000,
        output_tokens=400,
        cost_usd=0.009,
    )
    registry.record_citation_validation(is_valid=False, issue_codes=["unknown_evidence_id"])
    registry.record_run_completed(status="warning", duration_ms=250.0)
    registry.record_error(source="budget")

    text = registry.render_prometheus()
    assert "# TYPE era_research_runs_total counter" in text
    assert 'era_research_runs_total{status="warning"} 1' in text
    assert 'era_tool_calls_total{status="ok",tool="sql_query"} 1' in text
    assert 'era_tool_calls_total{status="error",tool="web_search"} 1' in text
    assert 'era_tool_duration_seconds_count{tool="sql_query"} 1' in text
    assert (
        'era_tokens_total{model="claude-sonnet-4-6",provider="anthropic",type="input"} 1000' in text
    )
    assert (
        'era_estimated_cost_usd_total{model="claude-sonnet-4-6",provider="anthropic"} 0.009' in text
    )
    assert 'era_citation_validations_total{valid="false"} 1' in text
    assert 'era_citation_issues_total{code="unknown_evidence_id"} 1' in text
    assert 'era_errors_total{source="budget"} 1' in text


def test_rotating_file_and_sqlite_audit_sinks_persist_query_and_purge(tmp_path: Path) -> None:
    now = datetime(2026, 12, 28, 12, 0, tzinfo=UTC)
    old_ts = now - timedelta(days=120)
    recent_ts = now - timedelta(days=2)

    old_event = AuditEvent(
        run_id="run-old",
        trace_id="a" * 32,
        timestamp=old_ts,
        event_type="run_completed",
        node="orchestrator",
        tenant_id="acme",
        duration_ms=10.0,
        status="ok",
    )
    recent_event = AuditEvent(
        run_id="run-new",
        trace_id="b" * 32,
        timestamp=recent_ts,
        event_type="run_completed",
        node="orchestrator",
        tenant_id="acme",
        duration_ms=22.5,
        status="ok",
    )

    # 1. RotatingFileAuditSink with tiny max_bytes_per_file to exercise rotation + purge.
    log_dir = tmp_path / "audit_logs"
    file_sink = RotatingFileAuditSink(log_dir, max_bytes_per_file=200)
    file_sink.write(old_event)
    file_sink.write(recent_event)
    file_sink.write(recent_event.model_copy(update={"event_id": "extra-evt-1", "node": "router"}))
    assert len(list(log_dir.glob("audit-*.jsonl"))) >= 3
    assert len(file_sink.query(trace_id="b" * 32)) == 2
    assert len(file_sink.query(run_id="run-old", tenant_id="acme")) == 1

    purged_files = file_sink.purge_expired(retention_days=90, now=now)
    assert purged_files == 1
    assert file_sink.query(run_id="run-old") == []
    assert len(file_sink.query(run_id="run-new")) == 2
    file_sink.close()

    # 2. SQLiteAuditSink persistence, query, and Art. 12 retention purge.
    db_path = tmp_path / "audit.sqlite3"
    sqlite_sink = SQLiteAuditSink(db_path)
    sqlite_sink.write(old_event)
    sqlite_sink.write(recent_event)
    assert len(sqlite_sink.query(trace_id="b" * 32)) == 1
    assert sqlite_sink.purge_expired(retention_days=90, now=now) == 1
    assert sqlite_sink.query(run_id="run-old") == []
    assert len(sqlite_sink.query(run_id="run-new")) == 1
    sqlite_sink.close()

    # 3. Settings factory creates expected sink types cleanly.
    assert create_audit_sink(Settings(audit_sink_backend="none")) is None
    built_file = create_audit_sink(
        Settings(audit_sink_backend="file", audit_sink_path=str(tmp_path / "factory_logs"))
    )
    assert isinstance(built_file, RotatingFileAuditSink)
    built_file.close()
    built_sql = create_audit_sink(
        Settings(audit_sink_backend="sqlite", audit_sink_path=str(tmp_path / "factory.db"))
    )
    assert isinstance(built_sql, SQLiteAuditSink)
    built_sql.close()


async def test_run_research_propagates_trace_id_cost_and_audit_sink() -> None:
    class _PaidMockLLM(MockLLM):
        provider = "openai"
        model = "custom-model"

        async def generate_structured(
            self,
            messages: Sequence[LLMMessage],
            schema: type[_TModel],
            *,
            temperature: float = 0.0,
            max_tokens: int = 2048,
        ) -> StructuredResult[_TModel]:
            res = await super().generate_structured(
                messages,
                schema,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            return StructuredResult(
                parsed=res.parsed,
                raw_text=res.raw_text,
                usage=LLMUsage(
                    provider="openai",
                    model="custom-model",
                    input_tokens=4_000,
                    output_tokens=1_000,
                ),
            )

    sink = SQLiteAuditSink()
    metrics = MetricsRegistry()
    expected_trace_id = "1234567890abcdef1234567890abcdef"
    pricing = parse_model_pricing_json('{"custom-model": {"input": 2.0, "output": 8.0}}')

    set_audit_sink(sink)
    try:
        result = await run_research(
            "Compara ventas de 2025 con tendencias del mercado europeo",
            llm=_PaidMockLLM(),
            tenant_id="acme",
            trace_id=expected_trace_id,
            metrics=metrics,
            pricing_overrides=pricing,
        )
    finally:
        set_audit_sink(None)

    assert result.trace_id == expected_trace_id
    assert result.audit_trail
    assert all(ev.trace_id == expected_trace_id for ev in result.audit_trail)
    # 2 LLM calls (router + synthesize) * (4k * $2/1M + 1k * $8/1M) = 2 * $0.016 = $0.032
    assert result.estimated_cost_usd == 0.032
    completed_events = [ev for ev in result.audit_trail if ev.event_type == "run_completed"]
    assert completed_events[0].details["estimated_cost_usd"] == 0.032

    persisted = sink.query(trace_id=expected_trace_id)
    assert len(persisted) == len(result.audit_trail)
    assert "era_estimated_cost_usd_total" in metrics.render_prometheus()
    sink.close()
