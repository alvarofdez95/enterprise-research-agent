"""OpenTelemetry per-node tracing bridge, W3C trace_id propagation, and LangSmith alignment."""

import os
import re
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from enterprise_research_agent.config import Settings

_TRACE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_TRACEPARENT_RE = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")

_CURRENT_TRACE_ID: ContextVar[str | None] = ContextVar("era_trace_id", default=None)
_CURRENT_SPAN_ID: ContextVar[str | None] = ContextVar("era_span_id", default=None)

_OTEL_TRACER: Any | None = None


@dataclass
class RecordedSpan:
    """Lightweight in-process span wrapper mirrored onto OpenTelemetry when enabled."""

    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    attributes: dict[str, str | int | float | bool] = field(default_factory=dict)
    status: str = "ok"
    duration_ms: float = 0.0
    _otel_span: Any | None = field(default=None, repr=False)

    def set_attribute(self, key: str, value: str | int | float | bool | None) -> None:
        """Record a typed span attribute locally and on any active OpenTelemetry span."""
        if value is None:
            return
        self.attributes[key] = value
        if self._otel_span is not None:
            setter = getattr(self._otel_span, "set_attribute", None)
            if callable(setter):
                setter(key, value)

    def record_error(self, exc: BaseException) -> None:
        """Mark span failed and attach exception details to OpenTelemetry when active."""
        self.status = "error"
        self.set_attribute("error.type", type(exc).__name__)
        if self._otel_span is not None:
            recorder = getattr(self._otel_span, "record_exception", None)
            if callable(recorder):
                recorder(exc)


def generate_trace_id() -> str:
    """Generate a W3C Trace Context compliant 32-hex-character trace_id."""
    return uuid.uuid4().hex


def generate_span_id() -> str:
    """Generate a W3C Trace Context compliant 16-hex-character span_id."""
    return uuid.uuid4().hex[:16]


def parse_traceparent_header(header_value: str | None) -> str | None:
    """Extract a validated 32-hex W3C trace_id from an incoming traceparent header."""
    if not header_value:
        return None
    match = _TRACEPARENT_RE.match(header_value.strip().lower())
    if not match:
        return None
    trace_id = match.group(1)
    if trace_id == "0" * 32:
        return None
    return trace_id


def normalize_trace_id(candidate: str | None) -> str:
    """Return candidate when valid W3C 32-hex trace_id; otherwise mint a new trace_id."""
    if candidate:
        cleaned = candidate.strip().lower()
        if _TRACE_ID_RE.match(cleaned) and cleaned != "0" * 32:
            return cleaned
    return generate_trace_id()


def current_trace_id() -> str | None:
    """Return the active trace_id in the current async/thread context, if any."""
    return _CURRENT_TRACE_ID.get()


def current_span_id() -> str | None:
    """Return the active span_id in the current async/thread context, if any."""
    return _CURRENT_SPAN_ID.get()


def set_otel_tracer(tracer: Any | None) -> None:
    """Register or clear an OpenTelemetry Tracer instance (useful for SDK setup and tests)."""
    global _OTEL_TRACER
    _OTEL_TRACER = tracer


def get_otel_tracer() -> Any | None:
    """Return the currently configured OpenTelemetry Tracer, or None when inactive."""
    return _OTEL_TRACER


def configure_tracing(settings: "Settings") -> dict[str, object]:
    """Configure optional OpenTelemetry tracing and LangSmith environment flags safely."""
    otel_active = False
    if settings.otel_enabled:
        try:
            from opentelemetry import trace
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider

            provider = TracerProvider(
                resource=Resource.create({"service.name": settings.otel_service_name})
            )
            if settings.otel_exporter_otlp_endpoint:
                from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                    OTLPSpanExporter,
                )
                from opentelemetry.sdk.trace.export import BatchSpanProcessor

                provider.add_span_processor(
                    BatchSpanProcessor(
                        OTLPSpanExporter(endpoint=settings.otel_exporter_otlp_endpoint)
                    )
                )
            trace.set_tracer_provider(provider)
            set_otel_tracer(trace.get_tracer(settings.otel_service_name))
            otel_active = True
        except ImportError:
            # OpenTelemetry SDK is optional; lightweight W3C trace_id tracking stays active.
            set_otel_tracer(None)
    else:
        set_otel_tracer(None)

    langsmith_active = False
    if settings.langsmith_tracing and settings.langsmith_api_key is not None:
        os.environ.setdefault("LANGSMITH_TRACING", "true")
        os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)
        os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key.get_secret_value())
        langsmith_active = True

    return {
        "otel_active": otel_active,
        "langsmith_active": langsmith_active,
        "service_name": settings.otel_service_name,
    }


def _extract_otel_trace_id(otel_span: Any) -> str | None:
    get_ctx = getattr(otel_span, "get_span_context", None)
    if not callable(get_ctx):
        return None
    ctx = get_ctx()
    raw_trace_id = getattr(ctx, "trace_id", None)
    if isinstance(raw_trace_id, int) and raw_trace_id > 0:
        return f"{raw_trace_id:032x}"
    return None


@contextmanager
def start_node_span(
    name: str,
    *,
    trace_id: str | None = None,
    attributes: Mapping[str, str | int | float | bool | None] | None = None,
    tracer: Any | None = None,
) -> Iterator[RecordedSpan]:
    """Create a per-node span propagating trace_id via ContextVar and optional OpenTelemetry."""
    parent_span_id = _CURRENT_SPAN_ID.get()
    active_tracer = tracer if tracer is not None else _OTEL_TRACER
    started = time.perf_counter()

    if active_tracer is not None:
        start_cm = active_tracer.start_as_current_span(name)
        with start_cm as otel_span:
            otel_trace_id = _extract_otel_trace_id(otel_span)
            resolved_trace_id = (
                normalize_trace_id(trace_id)
                if trace_id
                else (otel_trace_id or _CURRENT_TRACE_ID.get() or generate_trace_id())
            )
            span = RecordedSpan(
                name=name,
                trace_id=resolved_trace_id,
                span_id=generate_span_id(),
                parent_span_id=parent_span_id,
                _otel_span=otel_span,
            )
            if attributes:
                for key, val in attributes.items():
                    span.set_attribute(key, val)
            span.set_attribute("era.trace_id", resolved_trace_id)
            trace_token = _CURRENT_TRACE_ID.set(resolved_trace_id)
            span_token = _CURRENT_SPAN_ID.set(span.span_id)
            try:
                yield span
            except BaseException as exc:
                span.record_error(exc)
                raise
            finally:
                span.duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
                _CURRENT_SPAN_ID.reset(span_token)
                _CURRENT_TRACE_ID.reset(trace_token)
        return

    resolved_trace_id = (
        normalize_trace_id(trace_id)
        if trace_id
        else (_CURRENT_TRACE_ID.get() or generate_trace_id())
    )
    span = RecordedSpan(
        name=name,
        trace_id=resolved_trace_id,
        span_id=generate_span_id(),
        parent_span_id=parent_span_id,
    )
    if attributes:
        for key, val in attributes.items():
            span.set_attribute(key, val)
    span.set_attribute("era.trace_id", resolved_trace_id)

    trace_token = _CURRENT_TRACE_ID.set(resolved_trace_id)
    span_token = _CURRENT_SPAN_ID.set(span.span_id)
    try:
        yield span
    except BaseException as exc:
        span.record_error(exc)
        raise
    finally:
        span.duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        _CURRENT_SPAN_ID.reset(span_token)
        _CURRENT_TRACE_ID.reset(trace_token)
