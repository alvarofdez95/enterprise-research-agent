"""Persistent audit trail sinks with retention aligned with EU AI Act Art. 12."""

import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from enterprise_research_agent.config import Settings
    from enterprise_research_agent.observability.audit import AuditEvent


@runtime_checkable
class AuditSink(Protocol):
    """Contract for durable audit event sinks with configurable retention."""

    def write(self, event: "AuditEvent") -> None:
        """Persist a single immutable audit event."""
        ...

    def query(
        self,
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list["AuditEvent"]:
        """Query persisted audit events for compliance inspection."""
        ...

    def purge_expired(
        self,
        retention_days: int,
        *,
        now: datetime | None = None,
    ) -> int:
        """Delete audit records older than retention_days and return count removed."""
        ...

    def close(self) -> None:
        """Release underlying file handles or database connections."""
        ...


class RotatingFileAuditSink:
    """Append-only daily JSONL audit sink with size rotation and retention cleanup."""

    def __init__(
        self,
        directory: Path | str,
        *,
        max_bytes_per_file: int = 10_485_760,
    ) -> None:
        if max_bytes_per_file < 128:
            raise ValueError("max_bytes_per_file must be at least 128 bytes.")
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._max_bytes = max_bytes_per_file
        self._lock = threading.Lock()

    @property
    def directory(self) -> Path:
        return self._dir

    def _target_file_for_date(self, day_str: str) -> Path:
        base = self._dir / f"audit-{day_str}.jsonl"
        if not base.exists() or base.stat().st_size < self._max_bytes:
            return base
        idx = 1
        while True:
            rotated = self._dir / f"audit-{day_str}.{idx}.jsonl"
            if not rotated.exists() or rotated.stat().st_size < self._max_bytes:
                return rotated
            idx += 1

    def write(self, event: "AuditEvent") -> None:
        day_str = event.timestamp.astimezone(UTC).strftime("%Y-%m-%d")
        line = event.model_dump_json() + "\n"
        with self._lock:
            target = self._target_file_for_date(day_str)
            with target.open("a", encoding="utf-8") as handle:
                handle.write(line)

    def query(
        self,
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list["AuditEvent"]:
        from enterprise_research_agent.observability.audit import AuditEvent

        matches: list[AuditEvent] = []
        with self._lock:
            files = sorted(self._dir.glob("audit-*.jsonl"))
            for file_path in files:
                for raw_line in file_path.read_text(encoding="utf-8").splitlines():
                    stripped = raw_line.strip()
                    if not stripped:
                        continue
                    event = AuditEvent.model_validate_json(stripped)
                    if run_id is not None and event.run_id != run_id:
                        continue
                    if trace_id is not None and event.trace_id != trace_id:
                        continue
                    if tenant_id is not None and event.tenant_id != tenant_id:
                        continue
                    matches.append(event)
                    if len(matches) >= limit:
                        return matches
        return matches

    def purge_expired(
        self,
        retention_days: int,
        *,
        now: datetime | None = None,
    ) -> int:
        if retention_days < 1:
            raise ValueError("retention_days must be at least 1.")
        cutoff_date = ((now or datetime.now(UTC)) - timedelta(days=retention_days)).date()
        removed_files = 0
        with self._lock:
            for file_path in sorted(self._dir.glob("audit-*.jsonl")):
                stem = file_path.stem  # audit-YYYY-MM-DD or audit-YYYY-MM-DD.N
                date_part = stem.removeprefix("audit-").split(".", 1)[0]
                try:
                    file_date = datetime.strptime(date_part, "%Y-%m-%d").date()
                except ValueError:
                    continue
                if file_date < cutoff_date:
                    file_path.unlink(missing_ok=True)
                    removed_files += 1
        return removed_files

    def close(self) -> None:
        return None


_SQLITE_AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    trace_id TEXT,
    timestamp TEXT NOT NULL,
    event_type TEXT NOT NULL,
    node TEXT NOT NULL,
    tenant_id TEXT,
    duration_ms REAL NOT NULL,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_events_run ON audit_events (run_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_trace ON audit_events (trace_id);
CREATE INDEX IF NOT EXISTS idx_audit_events_ts ON audit_events (timestamp);
"""


class SQLiteAuditSink:
    """SQLite-backed immutable audit trail store with retention purge (EU AI Act Art. 12)."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        target = str(db_path) if db_path is not None else ":memory:"
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.executescript(_SQLITE_AUDIT_SCHEMA)
        self._conn.commit()

    def write(self, event: "AuditEvent") -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO audit_events (
                    event_id, run_id, trace_id, timestamp, event_type,
                    node, tenant_id, duration_ms, status, payload_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.run_id,
                    event.trace_id,
                    event.timestamp.astimezone(UTC).isoformat(),
                    event.event_type,
                    event.node,
                    event.tenant_id,
                    event.duration_ms,
                    event.status,
                    event.model_dump_json(),
                ),
            )
            self._conn.commit()

    def query(
        self,
        *,
        run_id: str | None = None,
        trace_id: str | None = None,
        tenant_id: str | None = None,
        limit: int = 200,
    ) -> list["AuditEvent"]:
        from enterprise_research_agent.observability.audit import AuditEvent

        clauses: list[str] = []
        params: list[Any] = []
        if run_id is not None:
            clauses.append("run_id = ?")
            params.append(run_id)
        if trace_id is not None:
            clauses.append("trace_id = ?")
            params.append(trace_id)
        if tenant_id is not None:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
        SELECT payload_json
        FROM audit_events
        {where_sql}
        ORDER BY timestamp ASC
        LIMIT ?
        """
        params.append(max(1, limit))

        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [AuditEvent.model_validate_json(str(row[0])) for row in rows]

    def purge_expired(
        self,
        retention_days: int,
        *,
        now: datetime | None = None,
    ) -> int:
        if retention_days < 1:
            raise ValueError("retention_days must be at least 1.")
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=retention_days)).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM audit_events WHERE timestamp < ?",
                (cutoff,),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def create_audit_sink(settings: "Settings") -> AuditSink | None:
    """Create the configured AuditSink from Settings, or None when disabled."""
    if settings.audit_sink_backend == "none":
        return None
    if settings.audit_sink_backend == "file":
        target_dir = settings.audit_sink_path or "audit-logs"
        return RotatingFileAuditSink(target_dir)
    if settings.audit_sink_backend == "sqlite":
        return SQLiteAuditSink(settings.audit_sink_path)
    raise ValueError(f"Unsupported audit_sink_backend: {settings.audit_sink_backend!r}")
