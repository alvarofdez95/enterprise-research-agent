"""Observability: structured audit trail, tracing, Prometheus metrics, cost, and sinks."""

from enterprise_research_agent.observability.audit import (
    AUDIT_LOGGER_NAME,
    AuditEvent,
    AuditEventType,
    AuditStatus,
    configure_json_logging,
    emit_audit_event,
    get_audit_sink,
    redact_audit_details,
    set_audit_sink,
)
from enterprise_research_agent.observability.metrics import (
    PROMETHEUS_CONTENT_TYPE,
    MetricsRegistry,
)
from enterprise_research_agent.observability.pricing import (
    DEFAULT_MODEL_PRICING_PER_1M_USD,
    PricingRates,
    estimate_token_cost_usd,
    estimate_usage_cost_usd,
    parse_model_pricing_json,
    resolve_model_pricing,
)
from enterprise_research_agent.observability.sink import (
    AuditSink,
    RotatingFileAuditSink,
    SQLiteAuditSink,
    create_audit_sink,
)
from enterprise_research_agent.observability.tracing import (
    RecordedSpan,
    configure_tracing,
    current_span_id,
    current_trace_id,
    generate_span_id,
    generate_trace_id,
    get_otel_tracer,
    normalize_trace_id,
    parse_traceparent_header,
    set_otel_tracer,
    start_node_span,
)

__all__ = [
    "AUDIT_LOGGER_NAME",
    "DEFAULT_MODEL_PRICING_PER_1M_USD",
    "PROMETHEUS_CONTENT_TYPE",
    "AuditEvent",
    "AuditEventType",
    "AuditSink",
    "AuditStatus",
    "MetricsRegistry",
    "PricingRates",
    "RecordedSpan",
    "RotatingFileAuditSink",
    "SQLiteAuditSink",
    "configure_json_logging",
    "configure_tracing",
    "create_audit_sink",
    "current_span_id",
    "current_trace_id",
    "emit_audit_event",
    "estimate_token_cost_usd",
    "estimate_usage_cost_usd",
    "generate_span_id",
    "generate_trace_id",
    "get_audit_sink",
    "get_otel_tracer",
    "normalize_trace_id",
    "parse_model_pricing_json",
    "parse_traceparent_header",
    "redact_audit_details",
    "resolve_model_pricing",
    "set_audit_sink",
    "set_otel_tracer",
    "start_node_span",
]
