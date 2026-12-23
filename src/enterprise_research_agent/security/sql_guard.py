"""AST-based SQL security guard enforcing read-only, allow-listed, tenant-scoped queries."""

import re
from typing import Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError


class SQLPolicyViolation(ValueError):
    """Raised when a SQL query violates read-only, table allow-list, tenant, or syntax policies."""


TenantEnforcementMode = Literal["inject", "reject"]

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


def _unwrap_parens(node: exp.Expression) -> exp.Expression:
    current = node
    while isinstance(current, exp.Paren):
        current = current.this
    return current


def _collect_top_level_and_conjuncts(node: exp.Expression) -> list[exp.Expression]:
    """Return top-level AND-chained predicates; OR nodes are returned intact as single items."""
    unwrapped = _unwrap_parens(node)
    if isinstance(unwrapped, exp.And):
        return [
            *_collect_top_level_and_conjuncts(unwrapped.this),
            *_collect_top_level_and_conjuncts(unwrapped.expression),
        ]
    return [unwrapped]


def _direct_select_tables(select: exp.Select) -> list[exp.Table]:
    """Collect exp.Table sources referenced directly in a SELECT's FROM and JOIN clauses."""
    tables: list[exp.Table] = []
    from_node = select.args.get("from_")
    if from_node is not None and isinstance(from_node.this, exp.Table):
        tables.append(from_node.this)
    for join in select.args.get("joins") or []:
        if isinstance(join.this, exp.Table):
            tables.append(join.this)
    return tables


class SQLGuard:
    """Validates and normalizes LLM-generated SQL before database execution."""

    def __init__(
        self,
        *,
        allowed_tables: frozenset[str] = frozenset({"regions", "sales", "customers"}),
        tenant_scoped_tables: frozenset[str] = frozenset(),
        tenant_column: str = "tenant_id",
        tenant_param_name: str = "tenant_id",
        tenant_enforcement: TenantEnforcementMode = "inject",
        max_rows: int = 100,
        allow_comments: bool = False,
        dialect: str = "sqlite",
    ) -> None:
        if max_rows <= 0:
            raise ValueError("max_rows must be positive.")
        if not tenant_column.strip():
            raise ValueError("tenant_column must be non-empty.")
        if not tenant_param_name.strip():
            raise ValueError("tenant_param_name must be non-empty.")
        self.allowed_tables = frozenset(name.lower() for name in allowed_tables)
        self.tenant_scoped_tables = frozenset(name.lower() for name in tenant_scoped_tables)
        self.tenant_column = tenant_column
        self.tenant_param_name = tenant_param_name
        self.tenant_enforcement = tenant_enforcement
        self.max_rows = max_rows
        self.allow_comments = allow_comments
        self.dialect = dialect

    def validate(self, sql: str, *, enforce_tenant: bool | None = None) -> str:
        """Parse SQL into an AST, enforce read-only/table/tenant policies, and cap rows."""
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

        should_enforce_tenant = (
            bool(self.tenant_scoped_tables) if enforce_tenant is None else enforce_tenant
        )
        if should_enforce_tenant and self.tenant_scoped_tables:
            self._enforce_tenant_predicates(ast, cte_names)

        ast = self._enforce_limit(ast)
        return ast.sql(dialect=self.dialect)

    def _has_parameterized_tenant_conjunct(
        self,
        select: exp.Select,
        qualifier: str,
        *,
        single_table: bool,
    ) -> bool:
        where_node = select.args.get("where")
        if where_node is None or where_node.this is None:
            return False

        target_col = self.tenant_column.lower()
        target_qual = qualifier.lower()
        for conjunct in _collect_top_level_and_conjuncts(where_node.this):
            if not isinstance(conjunct, exp.EQ):
                continue
            pairs = (
                (_unwrap_parens(conjunct.this), _unwrap_parens(conjunct.expression)),
                (_unwrap_parens(conjunct.expression), _unwrap_parens(conjunct.this)),
            )
            for col_side, param_side in pairs:
                if not isinstance(col_side, exp.Column) or not isinstance(
                    param_side, exp.Placeholder
                ):
                    continue
                if col_side.name.lower() != target_col:
                    continue
                if param_side.name != self.tenant_param_name:
                    continue
                col_table = col_side.table.lower()
                if col_table == target_qual or (not col_table and single_table):
                    return True
        return False

    def _enforce_tenant_predicates(
        self,
        ast: exp.Select | exp.Union,
        cte_names: set[str],
    ) -> None:
        for cte_name in cte_names:
            if cte_name in self.tenant_scoped_tables:
                raise SQLPolicyViolation(
                    f"CTE name '{cte_name}' cannot shadow tenant-scoped table."
                )

        for select in ast.find_all(exp.Select):
            direct_tables = _direct_select_tables(select)
            single_table = len(direct_tables) == 1
            for table in direct_tables:
                table_name = table.name.lower()
                if table_name not in self.tenant_scoped_tables or table_name in cte_names:
                    continue
                qualifier = table.alias_or_name
                if self._has_parameterized_tenant_conjunct(
                    select,
                    qualifier,
                    single_table=single_table,
                ):
                    continue
                if self.tenant_enforcement == "reject":
                    raise SQLPolicyViolation(
                        f"Query on tenant-scoped table '{table_name}' must filter by "
                        f"{qualifier}.{self.tenant_column} = :{self.tenant_param_name}."
                    )
                predicate = exp.EQ(
                    this=exp.column(self.tenant_column, table=qualifier),
                    expression=exp.Placeholder(this=self.tenant_param_name),
                )
                select.where(predicate, copy=False)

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
