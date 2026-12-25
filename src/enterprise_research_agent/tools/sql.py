"""Safe read-only SQL research tool protected by SQLGuard AST validation and SQLite query_only."""

import hashlib
import re
import sqlite3
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from enterprise_research_agent.llm.protocol import LLMClient
from enterprise_research_agent.observability.audit import emit_audit_event
from enterprise_research_agent.prompts.research import build_nl_to_sql_messages
from enterprise_research_agent.schemas.research import Evidence, ToolName
from enterprise_research_agent.schemas.sql import GeneratedSQL
from enterprise_research_agent.security.sql_guard import SQLGuard, SQLPolicyViolation

_YEAR_TOKEN_RE = re.compile(r"\b20\d{2}\b")

DEMO_SQL_SCHEMA_AND_SEED = """
CREATE TABLE IF NOT EXISTS regions (
    region_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    country_group TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    customer_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    region_id INTEGER NOT NULL REFERENCES regions(region_id),
    sector TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    nrr_pct REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sales (
    sale_id INTEGER PRIMARY KEY,
    region_id INTEGER NOT NULL REFERENCES regions(region_id),
    tenant_id TEXT NOT NULL,
    fiscal_year INTEGER NOT NULL,
    quarter TEXT NOT NULL,
    revenue_eur REAL NOT NULL,
    deals_closed INTEGER NOT NULL
);

INSERT OR IGNORE INTO regions (region_id, name, country_group) VALUES
    (1, 'North', 'Spain-Basque-Navarra'),
    (2, 'South', 'Spain-Andalucia-Levante'),
    (3, 'East', 'Spain-Catalonia'),
    (4, 'West', 'Iberia-Atlantic');

INSERT OR IGNORE INTO customers (customer_id, name, region_id, sector, tenant_id, nrr_pct) VALUES
    (1, 'ACME Industrial', 1, 'Manufacturing', 'acme', 114.0),
    (2, 'Iberia Machine Tools', 1, 'Manufacturing', 'acme', 108.5),
    (3, 'Sur Logistics Group', 2, 'Logistics', 'acme', 102.0),
    (4, 'Beta Robotics GmbH', 3, 'Robotics', 'beta-corp', 121.0);

INSERT OR IGNORE INTO sales
    (sale_id, region_id, tenant_id, fiscal_year, quarter, revenue_eur, deals_closed)
VALUES
    (1, 1, 'acme', 2024, 'H1', 1710000.0, 14),
    (2, 1, 'acme', 2024, 'H2', 1850000.0, 16),
    (3, 1, 'acme', 2025, 'H1', 1980000.0, 18),
    (4, 1, 'acme', 2025, 'H2', 2220000.0, 22),
    (5, 2, 'acme', 2024, 'H1', 1380000.0, 11),
    (6, 2, 'acme', 2024, 'H2', 1460000.0, 12),
    (7, 2, 'acme', 2025, 'H1', 1510000.0, 13),
    (8, 2, 'acme', 2025, 'H2', 1590000.0, 14),
    (9, 3, 'acme', 2024, 'H1', 1020000.0, 9),
    (10, 3, 'acme', 2024, 'H2', 1080000.0, 10),
    (11, 3, 'acme', 2025, 'H1', 1140000.0, 11),
    (12, 3, 'acme', 2025, 'H2', 1210000.0, 12),
    (13, 4, 'acme', 2024, 'H1', 820000.0, 7),
    (14, 4, 'acme', 2024, 'H2', 880000.0, 8),
    (15, 4, 'acme', 2025, 'H1', 890000.0, 8),
    (16, 4, 'acme', 2025, 'H2', 930000.0, 9),
    (17, 3, 'beta-corp', 2024, 'H1', 500000.0, 5),
    (18, 3, 'beta-corp', 2024, 'H2', 550000.0, 6),
    (19, 3, 'beta-corp', 2025, 'H1', 620000.0, 7),
    (20, 3, 'beta-corp', 2025, 'H2', 740000.0, 8),
    (21, 1, 'beta-corp', 2024, 'H1', 400000.0, 4),
    (22, 1, 'beta-corp', 2024, 'H2', 450000.0, 5),
    (23, 1, 'beta-corp', 2025, 'H1', 510000.0, 6),
    (24, 1, 'beta-corp', 2025, 'H2', 540000.0, 6);
"""


def create_seeded_sqlite_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Create and seed a demo SQLite database, then switch the connection to read-only mode."""
    target = str(db_path) if db_path is not None else ":memory:"
    conn = sqlite3.connect(target, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(DEMO_SQL_SCHEMA_AND_SEED)
    conn.commit()
    # Engine-level read-only defense in depth (blocks writes even if AST guard were bypassed).
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _format_rows(columns: list[str], rows: list[tuple[Any, ...]]) -> str:
    if not rows:
        return "No matching rows returned."
    header = " | ".join(columns)
    separator = " | ".join("---" for _ in columns)
    body = [" | ".join(str(cell) for cell in row) for row in rows]
    return "\n".join([header, separator, *body])


class SafeSQLTool:
    """Read-only SQL ResearchTool combining AST guardrails, tenant scoping, and query_only."""

    name: ToolName = "sql_query"

    def __init__(
        self,
        *,
        connection: sqlite3.Connection | None = None,
        guard: SQLGuard | None = None,
        db_path: Path | None = None,
        llm: LLMClient | None = None,
        schema_description: str | None = None,
    ) -> None:
        self._owns_connection = connection is None
        self._connection = connection or create_seeded_sqlite_connection(db_path=db_path)
        self.guard = guard or SQLGuard(
            allowed_tables=frozenset({"regions", "sales", "customers"}),
            tenant_scoped_tables=frozenset({"sales", "customers"}),
            max_rows=50,
            dialect="sqlite",
        )
        self._llm = llm
        self._schema_description = schema_description or self._introspect_allowed_schema()

    def _introspect_allowed_schema(self) -> str:
        """Read CREATE TABLE DDL strictly for allow-listed tables to guide NL-to-SQL prompts."""
        allowed = sorted(self.guard.allowed_tables)
        if not allowed:
            return ""
        placeholders = ", ".join("?" for _ in allowed)
        cursor = self._connection.execute(
            f"SELECT sql FROM sqlite_master "
            f"WHERE type = 'table' AND LOWER(name) IN ({placeholders}) "
            f"ORDER BY name",
            tuple(allowed),
        )
        ddl_rows = [str(row[0]).strip() for row in cursor.fetchall() if row[0]]
        return ";\n\n".join(ddl_rows) + (";" if ddl_rows else "")

    def close(self) -> None:
        """Close the underlying SQLite connection if it was created by this tool."""
        if self._owns_connection:
            self._connection.close()

    def ping(self) -> bool:
        """Verify the read-only SQLite connection responds to a lightweight probe."""
        cursor = self._connection.execute("SELECT 1")
        row = cursor.fetchone()
        return row is not None and int(row[0]) == 1

    def _plan_sql(self, query: str) -> tuple[str, str]:
        """Map natural-language business queries onto parameterized, tenant-scoped SQL queries."""
        normalized = query.lower()
        distinct_years = set(_YEAR_TOKEN_RE.findall(normalized))

        if (
            len(distinct_years) >= 2
            or "yoy" in normalized
            or "crecimiento" in normalized
            or "growth" in normalized
        ):
            sql = (
                "WITH latest_year AS ("
                "  SELECT MAX(s.fiscal_year) AS max_year "
                "  FROM sales s "
                "  WHERE s.tenant_id = :tenant_id"
                "), "
                "yearly AS ("
                "  SELECT r.name AS region, s.fiscal_year, SUM(s.revenue_eur) AS total_eur "
                "  FROM sales s "
                "  JOIN regions r ON s.region_id = r.region_id "
                "  WHERE s.tenant_id = :tenant_id "
                "  GROUP BY r.name, s.fiscal_year"
                ") "
                "SELECT y_curr.region, "
                "y_prev.fiscal_year AS prev_year, "
                "ROUND(y_prev.total_eur, 0) AS prev_revenue_eur, "
                "y_curr.fiscal_year AS current_year, "
                "ROUND(y_curr.total_eur, 0) AS current_revenue_eur, "
                "ROUND(((y_curr.total_eur - y_prev.total_eur) / y_prev.total_eur) * 100.0, 1) "
                "AS yoy_pct "
                "FROM yearly y_curr "
                "JOIN latest_year ly ON y_curr.fiscal_year = ly.max_year "
                "JOIN yearly y_prev "
                "  ON y_curr.region = y_prev.region "
                " AND y_prev.fiscal_year = ly.max_year - 1 "
                "ORDER BY yoy_pct DESC"
            )
            return "Regional YoY Growth (SQL)", sql

        has_sales_terms = any(
            word in normalized
            for word in ("sales", "ventas", "revenue", "facturacion", "facturación")
        )
        if not has_sales_terms and any(
            word in normalized for word in ("customer", "cliente", "account", "nrr", "sector")
        ):
            sql = (
                "SELECT c.name AS customer, r.name AS region, c.sector, c.nrr_pct "
                "FROM customers c "
                "JOIN regions r ON c.region_id = r.region_id "
                "WHERE c.tenant_id = :tenant_id "
                "ORDER BY c.nrr_pct DESC"
            )
            return "Customer Retention by Region (SQL)", sql

        sql = (
            "WITH latest_year AS ("
            "  SELECT MAX(s.fiscal_year) AS max_year "
            "  FROM sales s "
            "  WHERE s.tenant_id = :tenant_id"
            ") "
            "SELECT r.name AS region, s.fiscal_year, "
            "ROUND(SUM(s.revenue_eur), 0) AS total_revenue_eur, "
            "SUM(s.deals_closed) AS total_deals "
            "FROM sales s "
            "JOIN regions r ON s.region_id = r.region_id "
            "JOIN latest_year ly ON s.fiscal_year = ly.max_year "
            "WHERE s.tenant_id = :tenant_id "
            "GROUP BY r.name, s.fiscal_year "
            "ORDER BY total_revenue_eur DESC"
        )
        return "Regional Sales Summary (Latest Fiscal Year, SQL)", sql

    def execute_sql(
        self,
        sql: str,
        *,
        params: Mapping[str, Any] | Sequence[Any] | None = None,
        title: str = "SQL Query Result",
        tenant_id: str | None = None,
        extra_metadata: Mapping[str, Any] | None = None,
        sql_source: str = "direct",
    ) -> Evidence:
        """Validate SQL via SQLGuard and execute with bound parameters in read-only mode."""
        try:
            validated_sql = self.guard.validate(sql)
        except SQLPolicyViolation as exc:
            emit_audit_event(
                run_id="sql_guard",
                event_type="sql_policy_violation",
                node="sql_guard",
                tenant_id=tenant_id,
                status="warning",
                details={
                    "reason": str(exc),
                    "source": sql_source,
                    "dialect": self.guard.dialect,
                },
            )
            raise

        tenant_param = f":{self.guard.tenant_param_name}"

        if params is None or isinstance(params, Mapping):
            bound_params: dict[str, Any] = dict(params) if params is not None else {}
            bound_params[self.guard.tenant_param_name] = tenant_id
            cursor = self._connection.execute(validated_sql, bound_params)
        else:
            if tenant_param in validated_sql:
                raise SQLPolicyViolation(
                    "Positional parameters cannot be combined with enforced tenant scoping; "
                    "pass named parameters as a mapping."
                )
            cursor = self._connection.execute(validated_sql, tuple(params))

        columns = [desc[0] for desc in (cursor.description or ())]
        rows = [tuple(row) for row in cursor.fetchall()]

        query_hash = hashlib.sha256(validated_sql.encode("utf-8")).hexdigest()[:10]
        table_text = _format_rows(columns, rows)
        metadata: dict[str, Any] = {
            "row_count": len(rows),
            "dialect": self.guard.dialect,
            **(dict(extra_metadata) if extra_metadata else {}),
        }
        return Evidence(
            evidence_id="E1",
            source_type="sql_query",
            title=title,
            content=f"Executed SQL:\n{validated_sql}\n\nResults:\n{table_text}",
            origin_id=f"sql:{query_hash}",
            trust_level="verified_internal",
            tenant_id=tenant_id,
            metadata=metadata,
        )

    async def _generate_sql_with_llm(self, query: str) -> GeneratedSQL:
        if self._llm is None:
            raise RuntimeError("LLM client is not configured for NL-to-SQL generation.")
        messages = build_nl_to_sql_messages(
            query,
            schema_ddl=self._schema_description,
            allowed_tables=sorted(self.guard.allowed_tables),
            tenant_scoped_tables=sorted(self.guard.tenant_scoped_tables),
            dialect=self.guard.dialect,
        )
        result = await self._llm.generate_structured(messages, GeneratedSQL)
        return result.parsed

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        if self._llm is not None and self._llm.provider != "mock":
            generated = await self._generate_sql_with_llm(query)
            title = generated.title or "LLM-Generated SQL Analysis"
            return [
                self.execute_sql(
                    generated.sql,
                    title=title,
                    tenant_id=tenant_id,
                    sql_source=f"llm:{self._llm.provider}",
                    extra_metadata={
                        "sql_mode": "llm",
                        "rationale": generated.rationale,
                        "llm_provider": self._llm.provider,
                        "llm_model": self._llm.model,
                    },
                )
            ]

        title, sql = self._plan_sql(query)
        return [
            self.execute_sql(
                sql,
                title=title,
                tenant_id=tenant_id,
                sql_source="template",
                extra_metadata={"sql_mode": "template"},
            )
        ]
