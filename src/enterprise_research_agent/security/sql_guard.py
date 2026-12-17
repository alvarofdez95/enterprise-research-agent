"""AST-based SQL security guard enforcing read-only, single-statement, allow-listed queries."""

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class SQLPolicyViolation(ValueError):
    """Raised when a SQL query violates read-only, table allow-list, or syntax policies."""


_COMMENT_RE = re.compile(r"(--|/\*|\*/)")

_FORBIDDEN_NODE_NAMES: tuple[str, ...] = (
    "Insert",
    "Update",
    "Delete",
    "Drop",
    "Create",
    "Alter",
    "Merge",
    "TruncateTable",
    "Command",
    "Pragma",
    "Attach",
    "Detach",
    "Grant",
    "Revoke",
    "Copy",
    "LoadData",
    "Commit",
    "Rollback",
    "Transaction",
    "Into",
)

_FORBIDDEN_EXPRESSION_TYPES: tuple[type[exp.Expression], ...] = tuple(
    node_cls
    for name in _FORBIDDEN_NODE_NAMES
    if isinstance(node_cls := getattr(exp, name, None), type)
    and issubclass(node_cls, exp.Expression)
)

_DANGEROUS_FUNCTIONS: frozenset[str] = frozenset(
    {"load_extension", "pg_read_file", "pg_ls_dir", "lo_import", "lo_export"}
)


class SQLGuard:
    """Validates and normalizes LLM-generated SQL before database execution."""

    def __init__(
        self,
        *,
        allowed_tables: frozenset[str] = frozenset({"regions", "sales", "customers"}),
        max_rows: int = 100,
        allow_comments: bool = False,
        dialect: str = "sqlite",
    ) -> None:
        if max_rows <= 0:
            raise ValueError("max_rows must be positive.")
        self.allowed_tables = frozenset(name.lower() for name in allowed_tables)
        self.max_rows = max_rows
        self.allow_comments = allow_comments
        self.dialect = dialect

    def validate(self, sql: str) -> str:
        """Parse SQL into an AST, enforce read-only & table policies, and cap returned rows."""
        stripped = sql.strip()
        if not stripped:
            raise SQLPolicyViolation("SQL query cannot be empty.")

        if not self.allow_comments and _COMMENT_RE.search(stripped):
            raise SQLPolicyViolation("SQL comments are not allowed.")

        try:
            statements = [
                stmt for stmt in sqlglot.parse(stripped, read=self.dialect) if stmt is not None
            ]
        except ParseError as exc:
            raise SQLPolicyViolation(f"SQL syntax error: {exc}") from exc

        if len(statements) != 1:
            raise SQLPolicyViolation(
                f"Expected exactly 1 SQL statement, received {len(statements)}."
            )

        ast = statements[0]
        if not isinstance(ast, (exp.Select, exp.Union)):
            raise SQLPolicyViolation(
                f"Only SELECT/WITH read queries are allowed (got {type(ast).__name__})."
            )

        for node in ast.walk():
            if isinstance(node, _FORBIDDEN_EXPRESSION_TYPES):
                raise SQLPolicyViolation(
                    f"Forbidden SQL operation detected: {type(node).__name__}."
                )
            if isinstance(node, exp.Anonymous) and node.name.lower() in _DANGEROUS_FUNCTIONS:
                raise SQLPolicyViolation(f"Forbidden SQL function detected: '{node.name}'.")

        cte_names = {cte.alias_or_name.lower() for cte in ast.find_all(exp.CTE)}
        for table in ast.find_all(exp.Table):
            if table.db:
                raise SQLPolicyViolation(
                    f"Cross-schema table access is disallowed: '{table.db}.{table.name}'."
                )
            table_name = table.name.lower()
            if table_name and table_name not in cte_names and table_name not in self.allowed_tables:
                raise SQLPolicyViolation(f"Table '{table_name}' is not in the allowed tables list.")

        ast = self._enforce_limit(ast)
        return ast.sql(dialect=self.dialect)

    def _enforce_limit(self, ast: exp.Select | exp.Union) -> exp.Select | exp.Union:
        limit_node = ast.args.get("limit")
        if limit_node is None:
            return ast.limit(self.max_rows)

        expr = limit_node.expression
        if isinstance(expr, exp.Literal) and expr.is_int:
            requested = int(expr.this)
            if requested <= 0 or requested > self.max_rows:
                return ast.limit(self.max_rows)
            return ast

        return ast.limit(self.max_rows)
