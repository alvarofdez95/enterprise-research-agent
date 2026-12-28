"""Zero-dependency thread-safe Prometheus metrics registry for agent observability."""

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

DEFAULT_DURATION_BUCKETS: tuple[float, ...] = (
    0.005,
    0.01,
    0.025,
    0.05,
    0.1,
    0.25,
    0.5,
    1.0,
    2.5,
    5.0,
    10.0,
    30.0,
)

PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _escape_label_value(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _format_labels(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    joined = ",".join(f'{key}="{_escape_label_value(val)}"' for key, val in labels)
    return "{" + joined + "}"


@dataclass
class _HistogramSeries:
    buckets: tuple[float, ...]
    counts: list[int] = field(default_factory=list)
    total_count: int = 0
    total_sum: float = 0.0

    def __post_init__(self) -> None:
        if not self.counts:
            self.counts = [0] * len(self.buckets)

    def observe(self, value: float) -> None:
        clamped = max(0.0, float(value))
        self.total_count += 1
        self.total_sum += clamped
        for idx, upper in enumerate(self.buckets):
            if clamped <= upper:
                self.counts[idx] += 1


class MetricsRegistry:
    """Thread-safe collector emitting Prometheus exposition format without external deps."""

    def __init__(self, *, duration_buckets: Sequence[float] = DEFAULT_DURATION_BUCKETS) -> None:
        self._lock = threading.Lock()
        self._buckets = tuple(sorted(duration_buckets))
        self._counters: dict[str, dict[tuple[tuple[str, str], ...], float]] = {}
        self._counter_help: dict[str, str] = {}
        self._histograms: dict[str, dict[tuple[tuple[str, str], ...], _HistogramSeries]] = {}
        self._histogram_help: dict[str, str] = {}

        # Pre-register core metrics so /metrics always advertises schema metadata.
        self._register_counter(
            "era_research_runs_total",
            "Total research runs processed by outcome status.",
        )
        self._register_histogram(
            "era_research_run_duration_seconds",
            "End-to-end research run latency in seconds.",
        )
        self._register_counter(
            "era_tool_calls_total",
            "Total parallel tool invocations by tool name and status.",
        )
        self._register_histogram(
            "era_tool_duration_seconds",
            "Latency of individual tool executions in seconds.",
        )
        self._register_counter(
            "era_tokens_total",
            "Total LLM tokens consumed by direction, provider, and model.",
        )
        self._register_counter(
            "era_estimated_cost_usd_total",
            "Cumulative estimated LLM token cost in USD.",
        )
        self._register_counter(
            "era_citation_validations_total",
            "Total citation validation outcomes (valid=true|false).",
        )
        self._register_counter(
            "era_citation_issues_total",
            "Total deterministic citation validation issues by code.",
        )
        self._register_counter(
            "era_errors_total",
            "Total operational errors by source component.",
        )

    def _register_counter(self, name: str, help_text: str) -> None:
        self._counter_help.setdefault(name, help_text)
        self._counters.setdefault(name, {})

    def _register_histogram(self, name: str, help_text: str) -> None:
        self._histogram_help.setdefault(name, help_text)
        self._histograms.setdefault(name, {})

    def inc_counter(
        self,
        name: str,
        value: float = 1.0,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        if value < 0.0:
            return
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            series = self._counters.setdefault(name, {})
            series[key] = series.get(key, 0.0) + float(value)

    def observe_histogram(
        self,
        name: str,
        value: float,
        *,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        key = tuple(sorted((labels or {}).items()))
        with self._lock:
            series_map = self._histograms.setdefault(name, {})
            series = series_map.get(key)
            if series is None:
                series = _HistogramSeries(buckets=self._buckets)
                series_map[key] = series
            series.observe(value)

    def record_tool_execution(
        self,
        *,
        tool: str,
        duration_ms: float,
        status: str,
    ) -> None:
        """Record a single tool execution counter, latency histogram, and error counter."""
        self.inc_counter("era_tool_calls_total", 1.0, labels={"tool": tool, "status": status})
        self.observe_histogram(
            "era_tool_duration_seconds",
            max(0.0, duration_ms) / 1000.0,
            labels={"tool": tool},
        )
        if status == "error":
            self.inc_counter("era_errors_total", 1.0, labels={"source": "tool"})

    def record_tokens_and_cost(
        self,
        *,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
    ) -> None:
        """Record LLM token volume and estimated USD cost counters."""
        if input_tokens > 0:
            self.inc_counter(
                "era_tokens_total",
                float(input_tokens),
                labels={"type": "input", "provider": provider, "model": model},
            )
        if output_tokens > 0:
            self.inc_counter(
                "era_tokens_total",
                float(output_tokens),
                labels={"type": "output", "provider": provider, "model": model},
            )
        if cost_usd > 0.0:
            self.inc_counter(
                "era_estimated_cost_usd_total",
                cost_usd,
                labels={"provider": provider, "model": model},
            )

    def record_citation_validation(
        self,
        *,
        is_valid: bool,
        issue_codes: Sequence[str] = (),
    ) -> None:
        """Record citation validation validity and individual issue code counts."""
        self.inc_counter(
            "era_citation_validations_total",
            1.0,
            labels={"valid": "true" if is_valid else "false"},
        )
        for code in issue_codes:
            self.inc_counter("era_citation_issues_total", 1.0, labels={"code": code})

    def record_run_completed(self, *, status: str, duration_ms: float) -> None:
        """Record completed research run counter and end-to-end latency."""
        self.inc_counter("era_research_runs_total", 1.0, labels={"status": status})
        self.observe_histogram(
            "era_research_run_duration_seconds",
            max(0.0, duration_ms) / 1000.0,
        )

    def record_error(self, *, source: str) -> None:
        """Record an error event categorized by subsystem (api, budget, graph, tool)."""
        self.inc_counter("era_errors_total", 1.0, labels={"source": source})

    def render_prometheus(self) -> str:
        """Serialize all metrics into Prometheus text exposition format 0.0.4."""
        lines: list[str] = []
        with self._lock:
            for name in sorted(self._counters):
                help_text = self._counter_help.get(name, f"Counter {name}.")
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} counter")
                for labels, value in sorted(self._counters[name].items()):
                    formatted = (
                        f"{value:.6f}".rstrip("0").rstrip(".") if "." in f"{value}" else str(value)
                    )
                    lines.append(f"{name}{_format_labels(labels)} {formatted}")

            for name in sorted(self._histograms):
                help_text = self._histogram_help.get(name, f"Histogram {name}.")
                lines.append(f"# HELP {name} {help_text}")
                lines.append(f"# TYPE {name} histogram")
                for labels, series in sorted(self._histograms[name].items()):
                    for upper, count in zip(series.buckets, series.counts, strict=True):
                        bucket_labels = (*labels, ("le", str(upper)))
                        lines.append(f"{name}_bucket{_format_labels(bucket_labels)} {count}")
                    inf_labels = (*labels, ("le", "+Inf"))
                    lines.append(f"{name}_bucket{_format_labels(inf_labels)} {series.total_count}")
                    lines.append(f"{name}_sum{_format_labels(labels)} {series.total_sum:.6f}")
                    lines.append(f"{name}_count{_format_labels(labels)} {series.total_count}")

        return "\n".join(lines) + "\n"
