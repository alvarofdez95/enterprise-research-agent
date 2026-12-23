"""Safe read-only SQL research tool protected by SQLGuard AST validation and SQLite query_only."""

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from enterprise_research_agent.schemas.research import Evidence, ToolName
from enterprise_research_agent.security.sql_guard import SQLGuard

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
    (sale_id, region_id, fiscal_year, quarter, revenue_eur, deals_closed)
VALUES
    (1, 1, 2024, 'H1', 1710000.0, 14),
    (2, 1, 2024, 'H2', 1850000.0, 16),
    (3, 1, 2025, 'H1', 1980000.0, 18),
    (4, 1, 2025, 'H2', 2220000.0, 22),
    (5, 2, 2024, 'H1', 1380000.0, 11),
    (6, 2, 2024, 'H2', 1460000.0, 12),
    (7, 2, 2025, 'H1', 1510000.0, 13),
    (8, 2, 2025, 'H2', 1590000.0, 14),
    (9, 3, 2024, 'H1', 1020000.0, 9),
    (10, 3, 2024, 'H2', 1080000.0, 10),
    (11, 3, 2025, 'H1', 1140000.0, 11),
    (12, 3, 2025, 'H2', 1210000.0, 12),
    (13, 4, 2024, 'H1', 820000.0, 7),
    (14, 4, 2024, 'H2', 880000.0, 8),
    (15, 4, 2025, 'H1', 890000.0, 8),
    (16, 4, 2025, 'H2', 930000.0, 9);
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
    """Read-only SQL ResearchTool combining AST guardrails and SQLite query_only mode."""

    name: ToolName = "sql_query"

    def __init__(
        self,
        *,
        connection: sqlite3.Connection | None = None,
        guard: SQLGuard | None = None,
        db_path: Path | None = None,
    ) -> None:
        self._owns_connection = connection is None
        self._connection = connection or create_seeded_sqlite_connection(db_path=db_path)
        self.guard = guard or SQLGuard(
            allowed_tables=frozenset({"regions", "sales", "customers"}),
            max_rows=50,
            dialect="sqlite",
        )

    def close(self) -> None:
        """Close the underlying SQLite connection if it was created by this tool."""
        if self._owns_connection:
            self._connection.close()

    def _plan_sql(self, query: str, *, tenant_id: str | None = None) -> tuple[str, str]:
        """Map natural-language business queries onto clean guarded SQL queries."""
        normalized = query.lower()

        if (
            ("2024" in normalized and "2025" in normalized)
            or "yoy" in normalized
            or "crecimiento" in normalized
        ):
            sql = (
                "WITH yearly AS ("
                "  SELECT r.name AS region, s.fiscal_year, SUM(s.revenue_eur) AS total_eur "
                "  FROM sales s "
                "  JOIN regions r ON s.region_id = r.region_id "
                "  GROUP BY r.name, s.fiscal_year"
                ") "
                "SELECT y25.region, "
                "ROUND(y24.total_eur, 0) AS revenue_2024_eur, "
                "ROUND(y25.total_eur, 0) AS revenue_2025_eur, "
                "ROUND(((y25.total_eur - y24.total_eur) / y24.total_eur) * 100.0, 1) AS yoy_pct "
                "FROM yearly y25 "
                "JOIN yearly y24 ON y25.region = y24.region "
                "WHERE y25.fiscal_year = 2025 AND y24.fiscal_year = 2024 "
                "ORDER BY yoy_pct DESC"
            )
            return "2024 vs 2025 Regional YoY Growth (SQL)", sql

        has_sales_terms = any(
            word in normalized
            for word in ("sales", "ventas", "revenue", "facturacion", "facturación")
        )
        if not has_sales_terms and any(
            word in normalized for word in ("customer", "cliente", "account", "nrr", "sector")
        ):
            if tenant_id is not None:
                safe_tenant = tenant_id.replace("'", "")
                sql = (
                    "SELECT c.name AS customer, r.name AS region, c.sector, c.nrr_pct "
                    "FROM customers c "
                    "JOIN regions r ON c.region_id = r.region_id "
                    f"WHERE c.tenant_id = '{safe_tenant}' "
                    "ORDER BY c.nrr_pct DESC"
                )
            else:
                sql = (
                    "SELECT r.name AS region, COUNT(c.customer_id) AS customer_count, "
                    "ROUND(AVG(c.nrr_pct), 1) AS avg_nrr_pct "
                    "FROM customers c "
                    "JOIN regions r ON c.region_id = r.region_id "
                    "GROUP BY r.name "
                    "ORDER BY avg_nrr_pct DESC"
                )
            return "Customer Retention by Region (SQL)", sql

        sql = (
            "SELECT r.name AS region, s.fiscal_year, "
            "ROUND(SUM(s.revenue_eur), 0) AS total_revenue_eur, "
            "SUM(s.deals_closed) AS total_deals "
            "FROM sales s "
            "JOIN regions r ON s.region_id = r.region_id "
            "WHERE s.fiscal_year = 2025 "
            "GROUP BY r.name, s.fiscal_year "
            "ORDER BY total_revenue_eur DESC"
        )
        return "2025 Regional Sales Summary (SQL)", sql

    def execute_sql(
        self,
        sql: str,
        *,
        title: str = "SQL Query Result",
        tenant_id: str | None = None,
    ) -> Evidence:
        """Validate SQL via SQLGuard and execute in read-only mode, returning Evidence."""
        validated_sql = self.guard.validate(sql)
        cursor = self._connection.execute(validated_sql)
        columns = [desc[0] for desc in (cursor.description or ())]
        rows = [tuple(row) for row in cursor.fetchall()]

        query_hash = hashlib.sha256(validated_sql.encode("utf-8")).hexdigest()[:10]
        table_text = _format_rows(columns, rows)
        return Evidence(
            evidence_id="E1",
            source_type="sql_query",
            title=title,
            content=f"Executed SQL:\n{validated_sql}\n\nResults:\n{table_text}",
            origin_id=f"sql:{query_hash}",
            trust_level="verified_internal",
            tenant_id=tenant_id,
            metadata={"row_count": len(rows), "dialect": self.guard.dialect},
        )

    async def run(self, query: str, *, tenant_id: str | None = None) -> list[Evidence]:
        title, sql = self._plan_sql(query, tenant_id=tenant_id)
        return [self.execute_sql(sql, title=title, tenant_id=tenant_id)]
