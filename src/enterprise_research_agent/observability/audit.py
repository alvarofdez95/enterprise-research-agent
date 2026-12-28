"""Structured JSON audit trail for agent traceability (EU AI Act Art. 12 / AESIA)."""

import logging
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

from enterprise_research_agent.observability.sink import AuditSink
from enterprise_research_agent.observability.tracing import current_trace_id

AuditEventType = Literal[
    "run_started",
    "router_planned",
    "deep_round_planned",
    "deep_research_stopped",
    "tool_executed",
    "tool_failed",
    "tool_fallback_triggered",
    "evidence_fused",
    "report_synthesized",
    "report_repaired",
    "citations_validated",
    "budget_exceeded",
    "run_completed",
    "rag_ingested",
    "rag_store_empty",
    "auth_denied",
    "rate_limit_exceeded",
    "api_error",
    "sql_policy_violation",
    "run_deleted",
    "runs_purged",
    "document_deleted",
    "gdpr_erasure",
]

AuditStatus = Literal["ok", "warning", "error"]
AuditValue = str | int | float | bool | None

_SAFE_TOKEN_METRIC_KEYS: frozenset[str] = frozenset(
    {"input_tokens", "output_tokens", "total_tokens", "max_tokens"}
)
_SENSITIVE_KEY_FRAGMENTS: tuple[str, ...] = (
    "api_key",
    "secret",
    "password",
    "passwd",
    "authorization",
    "cookie",
    "private_key",
    "access_token",
    "auth_token",
)
_SECRET_VALUE_RE = re.compile(
    r"(sk-[a-zA-Z0-9_-]{8,}|Bearer\s+[a-zA-Z0-9._-]+|://[^/\s:@]+:[^/\s@]+@)",
    re.IGNORECASE,
)

AUDIT_LOGGER_NAME = "enterprise_research_agent.audit"

_ACTIVE_AUDIT_SINK: AuditSink | None = None


def set_audit_sink(sink: AuditSink | None) -> None:
    """Register or clear the active durable AuditSink receiving all emitted audit events."""
    global _ACTIVE_AUDIT_SINK
    _ACTIVE_AUDIT_SINK = sink


def get_audit_sink() -> AuditSink | None:
    """Return the currently active AuditSink, or None when disabled."""
    return _ACTIVE_AUDIT_SINK


def redact_audit_details(details: Mapping[str, AuditValue]) -> dict[str, AuditValue]:
    """Mask sensitive credential keys or secret patterns before emitting audit records."""
    sanitized: dict[str, AuditValue] = {}
    for key, value in details.items():
        lower_key = key.lower()
        if lower_key not in _SAFE_TOKEN_METRIC_KEYS and any(
            frag in lower_key for frag in _SENSITIVE_KEY_FRAGMENTS
        ):
            sanitized[key] = "[REDACTED]"
        elif isinstance(value, str) and _SECRET_VALUE_RE.search(value):
            sanitized[key] = _SECRET_VALUE_RE.sub("[REDACTED]", value)
        else:
            sanitized[key] = value
    return sanitized


class AuditEvent(BaseModel):
    """Single immutable structured audit event emitted during a research run."""

    event_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    run_id: str = Field(min_length=1)
    trace_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    event_type: AuditEventType
    node: str = Field(min_length=1)
    tenant_id: str | None = None
    duration_ms: float = Field(default=0.0, ge=0.0)
    status: AuditStatus = "ok"
    details: dict[str, AuditValue] = Field(default_factory=dict)


def emit_audit_event(
    *,
    run_id: str,
    event_type: AuditEventType,
    node: str,
    tenant_id: str | None = None,
    trace_id: str | None = None,
    duration_ms: float = 0.0,
    status: AuditStatus = "ok",
    details: Mapping[str, AuditValue] | None = None,
    logger: logging.Logger | None = None,
    sink: AuditSink | None = None,
) -> AuditEvent:
    """Create, redact, log, and optionally persist a single-line JSON audit event."""
    safe_details = redact_audit_details(details or {})
    resolved_trace_id = trace_id if trace_id is not None else current_trace_id()
    event = AuditEvent(
        run_id=run_id,
        trace_id=resolved_trace_id,
        event_type=event_type,
        node=node,
        tenant_id=tenant_id,
        duration_ms=round(max(0.0, duration_ms), 2),
        status=status,
        details=safe_details,
    )

    target_logger = logger or logging.getLogger(AUDIT_LOGGER_NAME)
    payload = event.model_dump_json()
    if status == "error":
        target_logger.error(payload)
    elif status == "warning":
        target_logger.warning(payload)
    else:
        target_logger.info(payload)

    target_sink = sink if sink is not None else _ACTIVE_AUDIT_SINK
    if target_sink is not None:
        try:
            target_sink.write(event)
        except Exception:
            target_logger.warning("Failed to persist audit event %s to sink.", event.event_id)

    return event


def configure_json_logging(level: str = "INFO") -> None:
    """Configure minimal structured line logging for audit events."""
    audit_logger = logging.getLogger(AUDIT_LOGGER_NAME)
    audit_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not audit_logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        audit_logger.addHandler(handler)
    audit_logger.propagate = False
