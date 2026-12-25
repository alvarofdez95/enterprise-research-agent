"""Persistent research run history with SQLite/Postgres backends, retention, and GDPR erasure."""

import sqlite3
import textwrap
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol, cast, runtime_checkable

from pydantic import BaseModel, Field

from enterprise_research_agent.config import Settings
from enterprise_research_agent.graph.builder import ResearchRunResult

RunStatus = Literal["ok", "warning"]
ExportFormat = Literal["md", "json", "pdf"]

_SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT,
    query TEXT NOT NULL,
    status TEXT NOT NULL,
    total_tokens INTEGER NOT NULL,
    steps_executed INTEGER NOT NULL,
    tool_calls_executed INTEGER NOT NULL,
    total_duration_ms REAL NOT NULL,
    citations_valid INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_research_runs_tenant_created
    ON research_runs (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_research_runs_created
    ON research_runs (created_at);

CREATE TABLE IF NOT EXISTS run_data_subjects (
    run_id TEXT NOT NULL REFERENCES research_runs(run_id) ON DELETE CASCADE,
    data_subject_id TEXT NOT NULL,
    PRIMARY KEY (run_id, data_subject_id)
);

CREATE INDEX IF NOT EXISTS idx_run_data_subjects_subject
    ON run_data_subjects (data_subject_id);
"""

_POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_runs (
    run_id TEXT PRIMARY KEY,
    tenant_id TEXT,
    query TEXT NOT NULL,
    status TEXT NOT NULL,
    total_tokens INTEGER NOT NULL,
    steps_executed INTEGER NOT NULL,
    tool_calls_executed INTEGER NOT NULL,
    total_duration_ms DOUBLE PRECISION NOT NULL,
    citations_valid BOOLEAN NOT NULL,
    error_count INTEGER NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_research_runs_tenant_created
    ON research_runs (tenant_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_research_runs_created
    ON research_runs (created_at);

CREATE TABLE IF NOT EXISTS run_data_subjects (
    run_id TEXT NOT NULL REFERENCES research_runs(run_id) ON DELETE CASCADE,
    data_subject_id TEXT NOT NULL,
    PRIMARY KEY (run_id, data_subject_id)
);

CREATE INDEX IF NOT EXISTS idx_run_data_subjects_subject
    ON run_data_subjects (data_subject_id);
"""


class StoredRunSummary(BaseModel):
    """Lightweight run history row returned by paginated listing endpoints."""

    run_id: str
    tenant_id: str | None = None
    query: str
    status: RunStatus
    total_tokens: int = Field(ge=0)
    steps_executed: int = Field(ge=0)
    tool_calls_executed: int = Field(default=0, ge=0)
    total_duration_ms: float = Field(ge=0.0)
    citations_valid: bool
    error_count: int = Field(default=0, ge=0)
    created_at: datetime


class StoredRunRecord(BaseModel):
    """Full persisted research execution record with provenance metadata."""

    run_id: str
    tenant_id: str | None = None
    status: RunStatus
    created_at: datetime
    data_subject_ids: list[str] = Field(default_factory=list)
    result: ResearchRunResult


class PaginatedRuns(BaseModel):
    """Paginated slice of stored research run summaries."""

    items: list[StoredRunSummary] = Field(default_factory=list)
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class RunErasureReceipt(BaseModel):
    """Verifiable GDPR Art. 17 erasure receipt for persisted research run history."""

    data_subject_id: str
    tenant_id: str | None = None
    deleted_run_ids: list[str] = Field(default_factory=list)
    verified_absent: bool
    erased_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


def _derive_run_status(result: ResearchRunResult) -> RunStatus:
    return "ok" if result.citation_validation.is_valid and not result.errors else "warning"


def _extract_data_subject_ids(result: ResearchRunResult) -> list[str]:
    subjects = {
        ev.data_subject_id.strip()
        for ev in result.evidence
        if ev.data_subject_id is not None and ev.data_subject_id.strip()
    }
    return sorted(subjects)


def _normalize_utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _format_iso_utc(dt: datetime) -> str:
    return _normalize_utc(dt).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _parse_iso_utc(raw: str | datetime) -> datetime:
    if isinstance(raw, datetime):
        return _normalize_utc(raw)
    cleaned = raw.replace("Z", "+00:00")
    return _normalize_utc(datetime.fromisoformat(cleaned))


def _pdf_escape(text: str) -> str:
    latin = text.encode("latin-1", errors="replace").decode("latin-1")
    return latin.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_run_pdf(record: StoredRunRecord) -> bytes:
    """Render a persisted research report into a valid multi-page PDF 1.4 document (stdlib only)."""
    result = record.result
    raw_lines: list[str] = [
        f"Enterprise Research Report - {record.run_id}",
        f"Tenant: {record.tenant_id or 'unscoped'} | Status: {record.status} | "
        f"Date: {_format_iso_utc(record.created_at)}",
        f"Query: {result.query}",
        "",
        "EXECUTIVE SUMMARY",
        result.report.executive_summary,
        "",
    ]

    if result.report.key_findings:
        raw_lines.append("KEY FINDINGS")
        for finding in result.report.key_findings:
            raw_lines.append(f"- [{finding.evidence_id}] {finding.claim}")
        raw_lines.append("")

    raw_lines.extend(["ANALYSIS", result.report.analysis, ""])

    if result.report.limitations:
        raw_lines.append("LIMITATIONS")
        for item in result.report.limitations:
            raw_lines.append(f"- {item}")
        raw_lines.append("")

    if result.evidence:
        raw_lines.append("SOURCES")
        for ev in result.evidence:
            ref = ev.url or ev.origin_id
            raw_lines.append(f"- [{ev.evidence_id}] {ev.title} ({ev.source_type}: {ref})")
        raw_lines.append("")

    raw_lines.append(result.report.generated_by_ai_notice)

    wrapped_lines: list[str] = []
    for line in raw_lines:
        if not line.strip():
            wrapped_lines.append("")
            continue
        wrapped_lines.extend(textwrap.wrap(line, width=88, break_long_words=True) or [""])

    lines_per_page = 48
    pages = [
        wrapped_lines[idx : idx + lines_per_page]
        for idx in range(0, max(1, len(wrapped_lines)), lines_per_page)
    ]

    # Object layout:
    # 1: Catalog, 2: Pages, 3: Helvetica Font, then per page: (Page obj, Content stream obj).
    objects: list[bytes] = []
    page_obj_ids = [4 + idx * 2 for idx in range(len(pages))]
    kids_ref = " ".join(f"{obj_id} 0 R" for obj_id in page_obj_ids)

    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids_ref}] /Count {len(pages)} >>".encode("ascii"))
    objects.append(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )

    for idx, page_lines in enumerate(pages):
        page_obj_id = 4 + idx * 2
        content_obj_id = page_obj_id + 1
        del page_obj_id
        stream_cmds = ["BT", "/F1 10 Tf", "50 790 Td", "14 TL"]
        for line_idx, text_line in enumerate(page_lines):
            escaped = _pdf_escape(text_line)
            if line_idx == 0:
                stream_cmds.append(f"({escaped}) Tj")
            else:
                stream_cmds.append(f"T* ({escaped}) Tj")
        stream_cmds.append("ET")
        stream_bytes = "\n".join(stream_cmds).encode("latin-1", errors="replace")

        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj_id} 0 R >>"
            ).encode("ascii")
        )
        objects.append(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj_num, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{obj_num} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")

    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


@runtime_checkable
class RunStore(Protocol):
    """Storage contract for tenant-scoped research run history, retention, and GDPR erasure."""

    def ensure_schema(self) -> None:
        """Create required tables and indexes if absent."""
        ...

    def save_run(
        self,
        result: ResearchRunResult,
        *,
        tenant_id: str | None = None,
        created_at: datetime | None = None,
    ) -> StoredRunRecord:
        """Persist or update a completed ResearchRunResult keyed by run_id."""
        ...

    def list_runs(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedRuns:
        """Return paginated run summaries scoped strictly to the authorized tenant."""
        ...

    def get_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> StoredRunRecord | None:
        """Return a single StoredRunRecord if it exists and belongs to the authorized tenant."""
        ...

    def delete_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> bool:
        """Delete a single run if it belongs to the authorized tenant, returning True if deleted."""
        ...

    def purge_expired(
        self,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        """Delete runs older than retention_days and return the number of rows removed."""
        ...

    def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> RunErasureReceipt:
        """Physically delete all historical runs referencing a data_subject_id (GDPR Art. 17)."""
        ...

    def close(self) -> None:
        """Release underlying database resources if owned by this store."""
        ...


class SQLiteRunStore:
    """SQLite-backed RunStore supporting both in-memory and file-persisted operation."""

    def __init__(
        self,
        *,
        db_path: Path | None = None,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        self._owns_connection = connection is None
        if connection is not None:
            self._conn = connection
        else:
            if db_path is not None:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                target = str(db_path)
            else:
                target = ":memory:"
            self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self.ensure_schema()

    def ensure_schema(self) -> None:
        self._conn.executescript(_SQLITE_SCHEMA)
        self._conn.commit()

    def save_run(
        self,
        result: ResearchRunResult,
        *,
        tenant_id: str | None = None,
        created_at: datetime | None = None,
    ) -> StoredRunRecord:
        ts = _normalize_utc(created_at)
        status = _derive_run_status(result)
        subjects = _extract_data_subject_ids(result)
        payload = result.model_dump_json()

        self._conn.execute(
            """
            INSERT INTO research_runs (
                run_id, tenant_id, query, status, total_tokens,
                steps_executed, tool_calls_executed, total_duration_ms,
                citations_valid, error_count, created_at, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (run_id) DO UPDATE SET
                tenant_id = excluded.tenant_id,
                query = excluded.query,
                status = excluded.status,
                total_tokens = excluded.total_tokens,
                steps_executed = excluded.steps_executed,
                tool_calls_executed = excluded.tool_calls_executed,
                total_duration_ms = excluded.total_duration_ms,
                citations_valid = excluded.citations_valid,
                error_count = excluded.error_count,
                created_at = excluded.created_at,
                payload_json = excluded.payload_json
            """,
            (
                result.run_id,
                tenant_id,
                result.query,
                status,
                result.total_tokens,
                result.steps_executed,
                result.tool_calls_executed,
                result.total_duration_ms,
                1 if result.citation_validation.is_valid else 0,
                len(result.errors),
                _format_iso_utc(ts),
                payload,
            ),
        )
        self._conn.execute("DELETE FROM run_data_subjects WHERE run_id = ?", (result.run_id,))
        for subject in subjects:
            self._conn.execute(
                "INSERT INTO run_data_subjects (run_id, data_subject_id) VALUES (?, ?)",
                (result.run_id, subject),
            )
        self._conn.commit()

        return StoredRunRecord(
            run_id=result.run_id,
            tenant_id=tenant_id,
            status=status,
            created_at=ts,
            data_subject_ids=subjects,
            result=result,
        )

    def _tenant_where(
        self,
        *,
        tenant_id: str | None,
        include_all_tenants: bool,
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if include_all_tenants:
            if tenant_id is not None:
                clauses.append("tenant_id = ?")
                params.append(tenant_id)
        elif tenant_id is None:
            clauses.append("tenant_id IS NULL")
        else:
            clauses.append("tenant_id = ?")
            params.append(tenant_id)
        return clauses, params

    def list_runs(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedRuns:
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        if search and search.strip():
            clauses.append("LOWER(query) LIKE ?")
            params.append(f"%{search.strip().lower()}%")

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        count_row = self._conn.execute(
            f"SELECT COUNT(*) FROM research_runs {where_sql}",
            tuple(params),
        ).fetchone()
        total = int(count_row[0]) if count_row is not None else 0

        rows = self._conn.execute(
            f"""
            SELECT run_id, tenant_id, query, status, total_tokens,
                   steps_executed, tool_calls_executed, total_duration_ms,
                   citations_valid, error_count, created_at
            FROM research_runs
            {where_sql}
            ORDER BY created_at DESC, run_id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()

        items = [
            StoredRunSummary(
                run_id=str(row["run_id"]),
                tenant_id=row["tenant_id"],
                query=str(row["query"]),
                status=cast(RunStatus, str(row["status"])),
                total_tokens=int(row["total_tokens"]),
                steps_executed=int(row["steps_executed"]),
                tool_calls_executed=int(row["tool_calls_executed"]),
                total_duration_ms=float(row["total_duration_ms"]),
                citations_valid=bool(row["citations_valid"]),
                error_count=int(row["error_count"]),
                created_at=_parse_iso_utc(str(row["created_at"])),
            )
            for row in rows
        ]
        return PaginatedRuns(items=items, total=total, limit=limit, offset=offset)

    def get_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> StoredRunRecord | None:
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        clauses.insert(0, "run_id = ?")
        params.insert(0, run_id)

        row = self._conn.execute(
            f"""
            SELECT run_id, tenant_id, status, created_at, payload_json
            FROM research_runs
            WHERE {" AND ".join(clauses)}
            """,
            tuple(params),
        ).fetchone()
        if row is None:
            return None

        subject_rows = self._conn.execute(
            "SELECT data_subject_id FROM run_data_subjects "
            "WHERE run_id = ? ORDER BY data_subject_id",
            (run_id,),
        ).fetchall()
        return StoredRunRecord(
            run_id=str(row["run_id"]),
            tenant_id=row["tenant_id"],
            status=cast(RunStatus, str(row["status"])),
            created_at=_parse_iso_utc(str(row["created_at"])),
            data_subject_ids=[str(r["data_subject_id"]) for r in subject_rows],
            result=ResearchRunResult.model_validate_json(str(row["payload_json"])),
        )

    def delete_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> bool:
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        clauses.insert(0, "run_id = ?")
        params.insert(0, run_id)

        cursor = self._conn.execute(
            f"DELETE FROM research_runs WHERE {' AND '.join(clauses)}",
            tuple(params),
        )
        self._conn.commit()
        return cursor.rowcount > 0

    def purge_expired(
        self,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        if retention_days <= 0:
            raise ValueError("retention_days must be positive.")
        cutoff = _normalize_utc(now) - timedelta(days=retention_days)
        cursor = self._conn.execute(
            "DELETE FROM research_runs WHERE created_at < ?",
            (_format_iso_utc(cutoff),),
        )
        self._conn.commit()
        return int(cursor.rowcount)

    def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> RunErasureReceipt:
        subject = data_subject_id.strip()
        if not subject:
            raise ValueError("data_subject_id cannot be blank.")

        if tenant_id is None:
            rows = self._conn.execute(
                "SELECT run_id FROM run_data_subjects WHERE data_subject_id = ? ORDER BY run_id",
                (subject,),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT s.run_id
                FROM run_data_subjects s
                JOIN research_runs r ON r.run_id = s.run_id
                WHERE s.data_subject_id = ? AND r.tenant_id = ?
                ORDER BY s.run_id
                """,
                (subject, tenant_id),
            ).fetchall()

        deleted_ids = [str(row[0]) for row in rows]
        if deleted_ids:
            placeholders = ", ".join("?" for _ in deleted_ids)
            self._conn.execute(
                f"DELETE FROM research_runs WHERE run_id IN ({placeholders})",
                tuple(deleted_ids),
            )
            self._conn.commit()

        if tenant_id is None:
            rem_row = self._conn.execute(
                "SELECT COUNT(*) FROM run_data_subjects WHERE data_subject_id = ?",
                (subject,),
            ).fetchone()
        else:
            rem_row = self._conn.execute(
                """
                SELECT COUNT(*)
                FROM run_data_subjects s
                JOIN research_runs r ON r.run_id = s.run_id
                WHERE s.data_subject_id = ? AND r.tenant_id = ?
                """,
                (subject, tenant_id),
            ).fetchone()
        remaining = int(rem_row[0]) if rem_row is not None else 0

        return RunErasureReceipt(
            data_subject_id=subject,
            tenant_id=tenant_id,
            deleted_run_ids=deleted_ids,
            verified_absent=remaining == 0,
        )

    def close(self) -> None:
        if self._owns_connection:
            self._conn.close()


class PostgresRunStore:
    """PostgreSQL-backed RunStore activated automatically when DATABASE_URL is configured."""

    def __init__(
        self,
        *,
        database_url: str | None = None,
        connection: Any | None = None,
    ) -> None:
        self._database_url = database_url
        self._injected_connection = connection
        self._schema_initialized = False

    def _connect(self) -> Any:
        if self._injected_connection is not None:
            return self._injected_connection
        if not self._database_url:
            raise ValueError("PostgresRunStore requires database_url.")
        try:
            import psycopg
        except ImportError as exc:
            raise RuntimeError(
                "The 'psycopg' package is not installed. Run: uv sync --extra pgvector"
            ) from exc
        return psycopg.connect(self._database_url)

    @contextmanager
    def _connection_scope(self) -> Iterator[Any]:
        if self._injected_connection is not None:
            yield self._injected_connection
            return
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute(_POSTGRES_SCHEMA)
            conn.commit()
        self._schema_initialized = True

    def _ensure_schema_once(self) -> None:
        if not self._schema_initialized:
            self.ensure_schema()

    def save_run(
        self,
        result: ResearchRunResult,
        *,
        tenant_id: str | None = None,
        created_at: datetime | None = None,
    ) -> StoredRunRecord:
        self._ensure_schema_once()
        ts = _normalize_utc(created_at)
        status = _derive_run_status(result)
        subjects = _extract_data_subject_ids(result)
        payload = result.model_dump_json()

        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO research_runs (
                        run_id, tenant_id, query, status, total_tokens,
                        steps_executed, tool_calls_executed, total_duration_ms,
                        citations_valid, error_count, created_at, payload_json
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (run_id) DO UPDATE SET
                        tenant_id = EXCLUDED.tenant_id,
                        query = EXCLUDED.query,
                        status = EXCLUDED.status,
                        total_tokens = EXCLUDED.total_tokens,
                        steps_executed = EXCLUDED.steps_executed,
                        tool_calls_executed = EXCLUDED.tool_calls_executed,
                        total_duration_ms = EXCLUDED.total_duration_ms,
                        citations_valid = EXCLUDED.citations_valid,
                        error_count = EXCLUDED.error_count,
                        created_at = EXCLUDED.created_at,
                        payload_json = EXCLUDED.payload_json
                    """,
                    (
                        result.run_id,
                        tenant_id,
                        result.query,
                        status,
                        result.total_tokens,
                        result.steps_executed,
                        result.tool_calls_executed,
                        result.total_duration_ms,
                        result.citation_validation.is_valid,
                        len(result.errors),
                        ts,
                        payload,
                    ),
                )
                cur.execute("DELETE FROM run_data_subjects WHERE run_id = %s", (result.run_id,))
                for subject in subjects:
                    cur.execute(
                        "INSERT INTO run_data_subjects (run_id, data_subject_id) VALUES (%s, %s)",
                        (result.run_id, subject),
                    )
            conn.commit()

        return StoredRunRecord(
            run_id=result.run_id,
            tenant_id=tenant_id,
            status=status,
            created_at=ts,
            data_subject_ids=subjects,
            result=result,
        )

    @staticmethod
    def _tenant_where(
        *,
        tenant_id: str | None,
        include_all_tenants: bool,
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if include_all_tenants:
            if tenant_id is not None:
                clauses.append("tenant_id = %s")
                params.append(tenant_id)
        elif tenant_id is None:
            clauses.append("tenant_id IS NULL")
        else:
            clauses.append("tenant_id = %s")
            params.append(tenant_id)
        return clauses, params

    def list_runs(
        self,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
        search: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedRuns:
        self._ensure_schema_once()
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        if search and search.strip():
            clauses.append("LOWER(query) LIKE %s")
            params.append(f"%{search.strip().lower()}%")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        with self._connection_scope() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM research_runs {where_sql}", tuple(params))
            count_row = cur.fetchone()
            total = int(count_row[0]) if count_row is not None else 0

            cur.execute(
                f"""
                SELECT run_id, tenant_id, query, status, total_tokens,
                       steps_executed, tool_calls_executed, total_duration_ms,
                       citations_valid, error_count, created_at
                FROM research_runs
                {where_sql}
                ORDER BY created_at DESC, run_id DESC
                LIMIT %s OFFSET %s
                """,
                (*params, limit, offset),
            )
            rows = cur.fetchall()

        items = [
            StoredRunSummary(
                run_id=str(row[0]),
                tenant_id=row[1],
                query=str(row[2]),
                status=cast(RunStatus, str(row[3])),
                total_tokens=int(row[4]),
                steps_executed=int(row[5]),
                tool_calls_executed=int(row[6]),
                total_duration_ms=float(row[7]),
                citations_valid=bool(row[8]),
                error_count=int(row[9]),
                created_at=_parse_iso_utc(row[10]),
            )
            for row in rows
        ]
        return PaginatedRuns(items=items, total=total, limit=limit, offset=offset)

    def get_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> StoredRunRecord | None:
        self._ensure_schema_once()
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        clauses.insert(0, "run_id = %s")
        params.insert(0, run_id)

        with self._connection_scope() as conn, conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT run_id, tenant_id, status, created_at, payload_json
                FROM research_runs
                WHERE {" AND ".join(clauses)}
                """,
                tuple(params),
            )
            row = cur.fetchone()
            if row is None:
                return None
            cur.execute(
                "SELECT data_subject_id FROM run_data_subjects "
                "WHERE run_id = %s ORDER BY data_subject_id",
                (run_id,),
            )
            subjects = [str(r[0]) for r in cur.fetchall()]

        return StoredRunRecord(
            run_id=str(row[0]),
            tenant_id=row[1],
            status=cast(RunStatus, str(row[2])),
            created_at=_parse_iso_utc(row[3]),
            data_subject_ids=subjects,
            result=ResearchRunResult.model_validate_json(str(row[4])),
        )

    def delete_run(
        self,
        run_id: str,
        *,
        tenant_id: str | None = None,
        include_all_tenants: bool = False,
    ) -> bool:
        self._ensure_schema_once()
        clauses, params = self._tenant_where(
            tenant_id=tenant_id,
            include_all_tenants=include_all_tenants,
        )
        clauses.insert(0, "run_id = %s")
        params.insert(0, run_id)

        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"DELETE FROM research_runs WHERE {' AND '.join(clauses)}",
                    tuple(params),
                )
                deleted = int(cur.rowcount) > 0
            conn.commit()
        return deleted

    def purge_expired(
        self,
        *,
        retention_days: int,
        now: datetime | None = None,
    ) -> int:
        if retention_days <= 0:
            raise ValueError("retention_days must be positive.")
        self._ensure_schema_once()
        cutoff = _normalize_utc(now) - timedelta(days=retention_days)
        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM research_runs WHERE created_at < %s", (cutoff,))
                deleted = int(cur.rowcount)
            conn.commit()
        return deleted

    def erase_by_data_subject(
        self,
        data_subject_id: str,
        *,
        tenant_id: str | None = None,
    ) -> RunErasureReceipt:
        subject = data_subject_id.strip()
        if not subject:
            raise ValueError("data_subject_id cannot be blank.")
        self._ensure_schema_once()

        with self._connection_scope() as conn:
            with conn.cursor() as cur:
                if tenant_id is None:
                    cur.execute(
                        "DELETE FROM research_runs "
                        "WHERE run_id IN ("
                        "  SELECT run_id FROM run_data_subjects WHERE data_subject_id = %s"
                        ") RETURNING run_id",
                        (subject,),
                    )
                else:
                    cur.execute(
                        "DELETE FROM research_runs "
                        "WHERE tenant_id = %s AND run_id IN ("
                        "  SELECT run_id FROM run_data_subjects WHERE data_subject_id = %s"
                        ") RETURNING run_id",
                        (tenant_id, subject),
                    )
                deleted_ids = sorted(str(r[0]) for r in cur.fetchall())

                if tenant_id is None:
                    cur.execute(
                        "SELECT COUNT(*) FROM run_data_subjects WHERE data_subject_id = %s",
                        (subject,),
                    )
                else:
                    cur.execute(
                        """
                        SELECT COUNT(*)
                        FROM run_data_subjects s
                        JOIN research_runs r ON r.run_id = s.run_id
                        WHERE s.data_subject_id = %s AND r.tenant_id = %s
                        """,
                        (subject, tenant_id),
                    )
                rem_row = cur.fetchone()
                remaining = int(rem_row[0]) if rem_row is not None else 0
            conn.commit()

        return RunErasureReceipt(
            data_subject_id=subject,
            tenant_id=tenant_id,
            deleted_run_ids=deleted_ids,
            verified_absent=remaining == 0,
        )

    def close(self) -> None:
        return None


def create_run_store(settings: Settings) -> RunStore:
    """Create a lazy PostgresRunStore when DATABASE_URL is configured, else SQLiteRunStore."""
    if settings.database_url is not None:
        return PostgresRunStore(
            database_url=settings.database_url.get_secret_value(),
        )

    sqlite_path = Path(settings.run_store_sqlite_path) if settings.run_store_sqlite_path else None
    return SQLiteRunStore(db_path=sqlite_path)
