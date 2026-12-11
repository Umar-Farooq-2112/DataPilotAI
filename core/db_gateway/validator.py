"""The SQL validator (SPEC-005 R6): pure functions, no I/O.

Parses with `sqlglot` (dialect `postgres`) and returns a `ValidatedSQL` or raises `SqlRejected`.
This is the second guardrail layer in `docs/architecture/security.md`: every statement that
reaches a customer database through the read path has passed `validate_sql` first. Defense in
depth (R6 acceptance #6) means even a bug here should not, by itself, let a statement through to
anything but a `dp_reader`-equivalent role with no write privileges.

`normalized_sql` is NOT the caller's original text: it is regenerated from the validated AST
(`tree.sql(dialect="postgres")`), which also happens to convert `:name` placeholders to the
`%(name)s` form psycopg expects for named parameters. Executing the regenerated text rather than
the original closes a class of parser-mismatch attacks (what sqlglot accepted is exactly what
runs, not a byte-identical copy of untrusted input). That same regeneration can also legitimately
render Postgres's own `%` modulo operator, or preserve a `LIKE '%foo%'` pattern's wildcard, as a
bare `%` in the text - `_escape_literal_percent` doubles every one of those (psycopg's own
documented fix for this) without touching a real `%(name)s` placeholder, so a bare `%` a caller
never wrote doesn't crash their statement with psycopg's "incomplete placeholder" error.
"""

import re
from typing import Literal, cast

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from core.connectors.base import ValidatedSQL, ValidatedWriteSQL

RejectionCode = str  # one of the codes below; kept as str so new codes don't need a type change

MULTIPLE_STATEMENTS = "multiple_statements"
NOT_SELECT = "not_select"
FORBIDDEN_STATEMENT = "forbidden_statement"
TABLE_NOT_ALLOWED = "table_not_allowed"
FUNCTION_NOT_ALLOWED = "function_not_allowed"
COLUMN_NOT_ALLOWED = "column_not_allowed"
PARAMETER_MISMATCH = "parameter_mismatch"
TOO_COMPLEX = "too_complex"
UNBOUNDED_UPDATE = "unbounded_update"
UNBOUNDED_DELETE = "unbounded_delete"
NO_PRIMARY_KEY = "no_primary_key"

MAX_STATEMENT_LENGTH = 20_000
MAX_NESTING_DEPTH = 30

# sqlglot's recursive-descent parser spends roughly 20 Python stack frames per nested
# parenthesis; well below 30 levels of *raw* nesting it can already exhaust the default
# recursion limit (observed failures from ~47 raw levels in isolation, lower under a deeper
# caller stack such as pytest or the API). A cheap pre-parse scan rejects obviously deep
# nesting before ever invoking the parser, so a crafted statement cannot turn "too complex"
# into an uncaught `RecursionError` instead of a clean `SqlRejected`.
MAX_RAW_PAREN_DEPTH = 20

_SYSTEM_SCHEMAS = frozenset({"pg_catalog", "information_schema", "pg_toast"})

# ADR-016: `core/analyzer/profiling.py` reads Postgres's own free `ANALYZE` statistics
# (`pg_stats.n_distinct`) as a distinct-count estimator when a table is read via `TABLESAMPLE`,
# and `pg_stat_user_tables` to judge whether that statistic is fresh enough to trust - both
# through this same validated path (never bypassing the gateway), so both system views need a
# narrow, explicit exception to the system-schema block below. Only metadata-shaped columns are
# allowed through (`n_distinct`, timestamps, counts) - never `pg_stats.most_common_vals` /
# `histogram_bounds`, which are themselves excerpts of real customer column values and would
# otherwise leak raw data around the masking guardrail (R4) through a system catalog.
_SYSTEM_STATS_VIEWS: dict[str, frozenset[str]] = {
    "pg_stats": frozenset({"schemaname", "tablename", "attname", "n_distinct"}),
    "pg_stat_user_tables": frozenset({"schemaname", "relname", "last_analyze", "last_autoanalyze"}),
}

# R6.5: denied function name patterns, matched against the unquoted, case-folded function name.
_DENIED_FUNCTION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"^pg_sleep\w*$",
        r"^pg_read_\w*$",
        r"^pg_ls_\w*$",
        r"^pg_stat_file$",
        r"^lo_\w*$",
        r"^dblink\w*$",
        r"^pg_terminate_backend$",
        r"^pg_cancel_backend$",
        r"^pg_advisory_\w*$",
        r"^pg_try_advisory_\w*$",
        r"^set_config$",
        r"^pg_reload_conf$",
        r"^pg_rotate_logfile$",
        r"^nextval$",
        r"^setval$",
        r"^currval$",
        r"^query_to_xml\w*$",
        r"^cursor_to_xml\w*$",
        r"^database_to_xml\w*$",
        r"^table_to_xml\w*$",
        r"^schema_to_xml\w*$",
        r"^xmlparse$",
        r"^xmlquery$",
        r"^xpath\w*$",
        r"^pg_logical_\w*$",
        r"^pg_replication_\w*$",
        r"^txid_\w*$",
    )
)

# R6.5: a small allow-list of ordinary functions permitted when schema-qualified as
# `pg_catalog.<name>` (string, math, date/time, aggregate/window functions and friends).
_ALLOWED_PG_CATALOG_PREFIXES = ("jsonb_", "array_")
_ALLOWED_PG_CATALOG_FUNCTIONS = frozenset(
    {
        "lower",
        "upper",
        "initcap",
        "length",
        "char_length",
        "octet_length",
        "substr",
        "substring",
        "trim",
        "ltrim",
        "rtrim",
        "btrim",
        "replace",
        "concat",
        "concat_ws",
        "split_part",
        "left",
        "right",
        "lpad",
        "rpad",
        "format",
        "now",
        "current_date",
        "current_time",
        "current_timestamp",
        "date_trunc",
        "date_part",
        "extract",
        "age",
        "to_char",
        "to_date",
        "to_timestamp",
        "to_number",
        "round",
        "ceil",
        "ceiling",
        "floor",
        "abs",
        "power",
        "sqrt",
        "cbrt",
        "mod",
        "sign",
        "exp",
        "ln",
        "log",
        "trunc",
        "coalesce",
        "nullif",
        "greatest",
        "least",
        "generate_series",
        "unnest",
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
        "first_value",
        "last_value",
        "percentile_cont",
        "percentile_disc",
        "stddev",
        "variance",
        "string_agg",
        "array_agg",
    }
)


class SqlRejected(ValueError):
    """Raised with a stable `code` (R6) naming why the statement was rejected."""

    def __init__(self, code: RejectionCode, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


_PLACEHOLDER_RE = re.compile(r"%\([A-Za-z_][A-Za-z0-9_]*\)s")


def _escape_literal_percent(sql: str) -> str:
    """Doubles every `%` that isn't part of a `%(name)s` placeholder, so psycopg's pyformat
    execution (`cur.execute(sql, params_dict)`) doesn't choke on a bare `%` the SQL legitimately
    contains (the modulo operator, a `LIKE` pattern's wildcard)."""
    parts: list[str] = []
    last = 0
    for match in _PLACEHOLDER_RE.finditer(sql):
        parts.append(sql[last : match.start()].replace("%", "%%"))
        parts.append(match.group(0))
        last = match.end()
    parts.append(sql[last:].replace("%", "%%"))
    return "".join(parts)


def validate_sql(
    sql_text: str,
    *,
    allowed_tables: frozenset[str],
    params: dict[str, object] | None = None,
) -> ValidatedSQL:
    """Validates `sql_text` against every rule in R6 and returns the accepted form, or raises
    `SqlRejected`. `allowed_tables` holds `schema.table` strings (every table the read login can
    see). `params` is the caller-supplied parameter dict, checked against the declared
    placeholders (R6.6)."""
    if len(sql_text) > MAX_STATEMENT_LENGTH:
        raise SqlRejected(TOO_COMPLEX, f"statement longer than {MAX_STATEMENT_LENGTH} characters")
    _reject_deep_raw_nesting(sql_text)

    tree = _parse_single_statement(sql_text)
    _reject_forbidden_shapes(tree)
    _reject_disallowed_tables(tree, allowed_tables)
    _reject_unsafe_stats_view_query(tree)
    _reject_disallowed_functions(tree)
    bound_params = _reject_bad_parameters(tree, params)
    _reject_too_complex(tree)

    try:
        normalized_sql = _escape_literal_percent(tree.sql(dialect="postgres"))
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None
    referenced_tables = _referenced_tables(tree)
    return ValidatedSQL(
        normalized_sql=normalized_sql,
        statement_type="select",
        params=bound_params,
        referenced_tables=referenced_tables,
    )


def _reject_deep_raw_nesting(sql_text: str) -> None:
    """Fast, pre-parse guard (see `MAX_RAW_PAREN_DEPTH`): counts raw `(`/`)` nesting without
    parsing. Over-counting inside string literals only makes this stricter, never weaker."""
    depth = 0
    for char in sql_text:
        if char == "(":
            depth += 1
            if depth > MAX_RAW_PAREN_DEPTH:
                raise SqlRejected(
                    TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
                )
        elif char == ")":
            depth = max(0, depth - 1)


def _parse_single_statement(sql_text: str) -> exp.Query:
    try:
        statements = sqlglot.parse(sql_text, dialect="postgres")
    except ParseError as exc:
        raise SqlRejected(NOT_SELECT, f"the statement does not parse as SQL: {exc}") from None
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None

    # R6.1: a bare `;` (leading/trailing/duplicated) produces an empty placeholder entry
    # (`None` or a content-free `Semicolon` node); comments attached to it don't count as a
    # second statement either. Only statements with real content are counted.
    real_statements = [
        stmt for stmt in statements if stmt is not None and not isinstance(stmt, exp.Semicolon)
    ]
    if len(real_statements) == 0:
        raise SqlRejected(NOT_SELECT, "no SQL statement found")
    if len(real_statements) > 1:
        raise SqlRejected(MULTIPLE_STATEMENTS, "only one SQL statement is allowed per request")

    tree = real_statements[0]
    if not isinstance(tree, exp.Query):
        raise SqlRejected(NOT_SELECT, "only SELECT statements are allowed")
    return tree


def _reject_forbidden_shapes(tree: exp.Query) -> None:
    for select in tree.find_all(exp.Select):
        if select.args.get("into") is not None:
            raise SqlRejected(NOT_SELECT, "SELECT INTO is not allowed")
        if select.args.get("locks"):
            raise SqlRejected(
                FORBIDDEN_STATEMENT, "locking clauses (FOR UPDATE/SHARE) are not allowed"
            )

    for cte in tree.find_all(exp.CTE):
        if not isinstance(cte.this, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise SqlRejected(
                FORBIDDEN_STATEMENT,
                f"data-modifying CTE ({type(cte.this).__name__}) is not allowed",
            )


def _fold_identifier(identifier: exp.Identifier | None, default: str = "") -> str:
    if identifier is None:
        return default
    value = str(identifier.this)
    return value if identifier.quoted else value.lower()


def _is_real_table(table: exp.Table) -> bool:
    """False for a table-valued function call in a FROM clause (`generate_series(...)`,
    `dblink(...)`, `unnest(...)`): sqlglot models these as `Table(this=<Func>)`, not a real
    table reference. Those function calls are checked by `_reject_disallowed_functions`
    instead; they have no `schema.table` identity to check against `allowed_tables`."""
    return isinstance(table.this, exp.Identifier)


def _table_key(table: exp.Table) -> str:
    schema = _fold_identifier(table.args.get("db"), "public")
    name = _fold_identifier(table.this)
    return f"{schema}.{name}"


def _referenced_tables(tree: exp.Query) -> frozenset[str]:
    return frozenset(
        _table_key(table) for table in tree.find_all(exp.Table) if _is_real_table(table)
    )


def _reject_disallowed_tables(tree: exp.Query, allowed_tables: frozenset[str]) -> None:
    cte_names = {cte.alias.lower() for cte in tree.find_all(exp.CTE) if cte.alias}
    for table in tree.find_all(exp.Table):
        if not _is_real_table(table):
            continue
        schema = _fold_identifier(table.args.get("db"), "public")
        name = _fold_identifier(table.this)
        if schema.lower() == "pg_catalog" and name.lower() in _SYSTEM_STATS_VIEWS:
            continue  # ADR-016: narrow, column-checked exception (_reject_unsafe_stats_view_query)
        if schema.lower() in _SYSTEM_SCHEMAS:
            raise SqlRejected(
                TABLE_NOT_ALLOWED, f"system catalog {schema}.{name} is not allowed in user SQL"
            )
        if table.args.get("db") is None and name.lower() in cte_names:
            continue  # an unqualified reference to one of this query's own CTEs
        key = f"{schema}.{name}"
        if key not in allowed_tables:
            raise SqlRejected(TABLE_NOT_ALLOWED, f"table {key} is not allowed for this connection")


def _reject_unsafe_stats_view_query(tree: exp.Query) -> None:
    """ADR-016: a query may reference `pg_catalog.pg_stats` or `pg_catalog.pg_stat_user_tables`
    (allowed by `_reject_disallowed_tables` above) only alone, never joined with another table
    (keeps resolving which columns belong to which table trivial), and only ever select columns
    from that view's own safe allow-list (never a column carrying raw customer values, like
    `pg_stats.most_common_vals`)."""
    real_tables = [table for table in tree.find_all(exp.Table) if _is_real_table(table)]
    stats_tables = [
        table
        for table in real_tables
        if _fold_identifier(table.args.get("db"), "public").lower() == "pg_catalog"
        and _fold_identifier(table.this).lower() in _SYSTEM_STATS_VIEWS
    ]
    if not stats_tables:
        return
    if len(real_tables) != len(stats_tables):
        raise SqlRejected(
            TABLE_NOT_ALLOWED,
            "a system statistics view cannot be queried together with any other table",
        )
    if len(stats_tables) > 1:
        raise SqlRejected(
            TABLE_NOT_ALLOWED, "only one system statistics view is allowed per statement"
        )
    view_name = _fold_identifier(stats_tables[0].this).lower()
    safe_columns = _SYSTEM_STATS_VIEWS[view_name]
    if tree.find(exp.Star) is not None:
        # `SELECT *` produces no `exp.Column` node for the loop below to check - it would
        # otherwise sail through this allow-list entirely and return every column, including
        # `most_common_vals`/`histogram_bounds` (real excerpted customer values), the exact leak
        # this function exists to prevent.
        raise SqlRejected(
            COLUMN_NOT_ALLOWED, f"SELECT * is not allowed against {view_name}; name columns"
        )
    for column in tree.find_all(exp.Column):
        if column.name.lower() not in safe_columns:
            raise SqlRejected(
                COLUMN_NOT_ALLOWED,
                f"column {column.name} of {view_name} is not on the allow-list",
            )


def _function_schema_and_name(func: exp.Func) -> tuple[str | None, str]:
    name = func.name.lower() if isinstance(func.name, str) else str(func.this).lower()
    parent = func.parent
    if isinstance(parent, exp.Dot) and parent.expression is func:
        left = parent.this
        schema = left.name.lower() if isinstance(left, exp.Identifier) else str(left).lower()
        return schema, name
    return None, name


def _reject_disallowed_functions(tree: exp.Expr) -> None:
    for func in tree.find_all(exp.Func):
        schema, name = _function_schema_and_name(func)

        if name == "current_setting":
            first_arg = func.expressions[0] if getattr(func, "expressions", None) else None
            if (
                isinstance(first_arg, exp.Literal)
                and first_arg.is_string
                and first_arg.this.lower().startswith("datapilot")
            ):
                raise SqlRejected(
                    FUNCTION_NOT_ALLOWED,
                    "current_setting of a datapilot-internal key is not allowed",
                )
            continue

        for pattern in _DENIED_FUNCTION_PATTERNS:
            if pattern.match(name):
                raise SqlRejected(FUNCTION_NOT_ALLOWED, f"function {name}() is not allowed")

        if schema == "pg_catalog":
            allowed = name in _ALLOWED_PG_CATALOG_FUNCTIONS or any(
                name.startswith(prefix) for prefix in _ALLOWED_PG_CATALOG_PREFIXES
            )
            if not allowed:
                raise SqlRejected(
                    FUNCTION_NOT_ALLOWED, f"pg_catalog.{name}() is not on the allow-list"
                )


def _reject_bad_parameters(tree: exp.Query, params: dict[str, object] | None) -> dict[str, object]:
    declared = {
        placeholder.this
        for placeholder in tree.find_all(exp.Placeholder)
        if isinstance(placeholder.this, str)
    }
    supplied_params = params or {}
    supplied = frozenset(supplied_params.keys())
    if declared != supplied:
        missing = declared - supplied
        extra = supplied - declared
        detail = []
        if missing:
            detail.append(f"missing: {sorted(missing)}")
        if extra:
            detail.append(f"unexpected: {sorted(extra)}")
        raise SqlRejected(PARAMETER_MISMATCH, "parameters do not match: " + "; ".join(detail))
    return dict(supplied_params)


def _tree_depth(node: exp.Expression) -> int:
    children: list[exp.Expression] = []
    for value in node.args.values():
        if isinstance(value, exp.Expression):
            children.append(value)
        elif isinstance(value, list):
            children.extend(item for item in value if isinstance(item, exp.Expression))
    if not children:
        return 1
    return 1 + max(_tree_depth(child) for child in children)


def _reject_too_complex(tree: exp.Query) -> None:
    try:
        depth = _tree_depth(cast(exp.Expression, tree))
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None
    if depth > MAX_NESTING_DEPTH:
        raise SqlRejected(TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels")


# ---- Write validation (SPEC-009 R1) -------------------------------------------------------
#
# `validate_write` is the write-side twin of `validate_sql` above: same parser, same defense in
# depth, same rejection codes where they apply, but accepting exactly one `UPDATE`, `INSERT` or
# (when `allow_delete`) `DELETE` instead of a `SELECT`. **Ambiguity resolved:** the spec's signature
# (`validate_write(sql, writable_tables, readable_tables)`) does not say what shape
# `writable_tables` is, but R1 also requires rejecting a target table with no primary key
# (`no_primary_key`), which needs primary-key metadata the caller already has from introspection
# (`SchemaSnapshot`). `writable_tables` is therefore `dict[schema.table, tuple[pk_column, ...]]`
# (an empty tuple means "no primary key"); `readable_tables` stays a plain `frozenset[str]` (only
# used to check tables referenced for reading, e.g. an `INSERT ... SELECT` source or an `UPDATE`
# subquery, never the write target).


def validate_write(
    sql_text: str,
    *,
    writable_tables: dict[str, tuple[str, ...]],
    readable_tables: frozenset[str],
    params: dict[str, object] | None = None,
    allow_delete: bool = False,
) -> ValidatedWriteSQL:
    """Validates `sql_text` as exactly one `UPDATE`, `INSERT` or (when `allow_delete`) `DELETE` and
    returns the accepted form, or raises `SqlRejected`. `writable_tables` maps every `schema.table`
    the write login may `INSERT`/`UPDATE` to its primary-key columns (empty tuple = no primary key).
    `readable_tables` holds every `schema.table` the write login may read from, for tables
    referenced only for reading (an `INSERT ... SELECT` source, an `UPDATE ... FROM`/subquery)."""
    if len(sql_text) > MAX_STATEMENT_LENGTH:
        raise SqlRejected(TOO_COMPLEX, f"statement longer than {MAX_STATEMENT_LENGTH} characters")
    _reject_deep_raw_nesting(sql_text)

    tree = _parse_single_write_statement(sql_text, allow_delete)
    _reject_write_cte(tree)
    kind, target_table_expr, where_present = _write_shape(tree)

    pk_columns = _reject_write_table_not_writable(target_table_expr, writable_tables)
    if not pk_columns:
        raise SqlRejected(
            NO_PRIMARY_KEY, f"table {_table_key(target_table_expr)} has no primary key"
        )
    if kind == "update" and not where_present:
        raise SqlRejected(UNBOUNDED_UPDATE, "UPDATE must have a WHERE clause")
    if kind == "delete" and not where_present:
        raise SqlRejected(UNBOUNDED_DELETE, "DELETE must have a WHERE clause")
    _reject_undo_unsafe_write(tree, pk_columns)

    _reject_other_referenced_tables(tree, target_table_expr, readable_tables)
    _reject_disallowed_functions(tree)
    bound_params = _reject_bad_parameters_any(tree, params)
    _reject_too_complex_any(tree)

    tree = _strip_returning(tree)
    try:
        normalized_sql = _escape_literal_percent(tree.sql(dialect="postgres"))
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None

    select_before_sql = None
    if kind in ("update", "delete"):
        where_node = tree.args.get("where")
        assert where_node is not None  # already enforced by the unbounded_* checks above
        update_target = tree.this
        from_sql = (
            update_target.sql(dialect="postgres")
            if isinstance(update_target, exp.Alias)
            else target_table_expr.sql(dialect="postgres")
        )
        select_before_sql = _escape_literal_percent(
            f"SELECT * FROM {from_sql} {where_node.sql(dialect='postgres')}"
        )

    return ValidatedWriteSQL(
        normalized_sql=normalized_sql,
        statement_kind=kind,
        table=_table_key(target_table_expr),
        pk_columns=pk_columns,
        params=bound_params,
        select_before_sql=select_before_sql,
        insert_columns=_insert_fingerprint_columns(tree),
    )


def _column_key(ident: exp.Expression) -> str:
    # Postgres folds unquoted identifiers to lower case, so `RETURNING *` keys come back that way.
    return ident.name if ident.args.get("quoted") else ident.name.lower()


def _reject_undo_unsafe_write(tree: exp.Expression, pk_columns: tuple[str, ...]) -> None:
    """Undo restores rows by primary key from a before-image. An upsert has no before-image for
    the row it overwrites, and an UPDATE that moves a key leaves the old key unrestorable; both
    would be undone by deleting a row that existed before the write."""
    if isinstance(tree, exp.Insert) and tree.args.get("conflict") is not None:
        raise SqlRejected(
            FORBIDDEN_STATEMENT,
            "INSERT ... ON CONFLICT is not supported: undo could not restore the existing row",
        )
    if isinstance(tree, exp.Update):
        for assignment in tree.expressions:
            for col in assignment.this.find_all(exp.Column):
                if _column_key(col.this) in pk_columns:
                    raise SqlRejected(
                        FORBIDDEN_STATEMENT,
                        f"UPDATE may not change primary-key column {_column_key(col.this)}",
                    )


_RUN_TIME_STABLE = (
    exp.Placeholder,
    exp.Literal,
    exp.Null,
    exp.Boolean,
    exp.Neg,
    exp.Cast,
    exp.DataType,
    exp.Paren,
)


def _insert_fingerprint_columns(tree: exp.Expression) -> tuple[str, ...]:
    """The columns an INSERT names whose values are the same at preview and at apply (SPEC-022
    R11): every named column for `INSERT ... SELECT`; for `VALUES`, only the columns given a
    placeholder or a literal in every row (not `DEFAULT`, `now()`, `gen_random_uuid()`, ...)."""
    if not (isinstance(tree, exp.Insert) and isinstance(tree.this, exp.Schema)):
        return ()
    names = [_column_key(c) for c in tree.this.expressions]
    source = tree.expression
    if not isinstance(source, exp.Values):
        return tuple(names)
    rows = [row.expressions if isinstance(row, exp.Tuple) else [row] for row in source.expressions]
    return tuple(
        name
        for i, name in enumerate(names)
        if all(
            i < len(row) and all(isinstance(n, _RUN_TIME_STABLE) for n in row[i].walk())
            for row in rows
        )
    )


def _parse_single_write_statement(sql_text: str, allow_delete: bool = False) -> exp.Expression:
    try:
        statements = sqlglot.parse(sql_text, dialect="postgres")
    except ParseError as exc:
        raise SqlRejected(
            FORBIDDEN_STATEMENT, f"the statement does not parse as SQL: {exc}"
        ) from None
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None

    real_statements = [
        stmt for stmt in statements if stmt is not None and not isinstance(stmt, exp.Semicolon)
    ]
    if len(real_statements) == 0:
        raise SqlRejected(FORBIDDEN_STATEMENT, "no SQL statement found")
    if len(real_statements) > 1:
        raise SqlRejected(MULTIPLE_STATEMENTS, "only one SQL statement is allowed per request")

    tree = real_statements[0]
    allowed = (exp.Update, exp.Insert, exp.Delete) if allow_delete else (exp.Update, exp.Insert)
    if not isinstance(tree, allowed):
        raise SqlRejected(
            FORBIDDEN_STATEMENT,
            f"only UPDATE or INSERT is allowed, got {type(tree).__name__}",
        )
    return tree


def _reject_write_cte(tree: exp.Expression) -> None:
    for cte in tree.find_all(exp.CTE):
        if not isinstance(cte.this, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise SqlRejected(
                FORBIDDEN_STATEMENT,
                f"data-modifying CTE ({type(cte.this).__name__}) is not allowed",
            )


def _write_shape(
    tree: exp.Expression,
) -> tuple[Literal["update", "insert", "delete"], exp.Table, bool]:
    if isinstance(tree, (exp.Update, exp.Delete)):
        target = tree.this
        table = target.this if isinstance(target, exp.Alias) else target
        if not isinstance(table, exp.Table):
            raise SqlRejected(
                FORBIDDEN_STATEMENT, f"{type(tree).__name__.upper()} target is not a plain table"
            )
        kind: Literal["update", "delete"] = "update" if isinstance(tree, exp.Update) else "delete"
        return kind, table, tree.args.get("where") is not None

    assert isinstance(tree, exp.Insert)
    target = tree.this
    table = target.this if isinstance(target, exp.Schema) else target
    if not isinstance(table, exp.Table):
        raise SqlRejected(FORBIDDEN_STATEMENT, "INSERT target is not a plain table")
    return "insert", table, True


def _reject_write_table_not_writable(
    table: exp.Table, writable_tables: dict[str, tuple[str, ...]]
) -> tuple[str, ...]:
    key = _table_key(table)
    if key not in writable_tables:
        raise SqlRejected(TABLE_NOT_ALLOWED, f"table {key} is not writable by this connection")
    return writable_tables[key]


def _reject_other_referenced_tables(
    tree: exp.Expression, target_table: exp.Table, readable_tables: frozenset[str]
) -> None:
    cte_names = {cte.alias.lower() for cte in tree.find_all(exp.CTE) if cte.alias}
    target_key = _table_key(target_table)
    for table in tree.find_all(exp.Table):
        if not _is_real_table(table) or table is target_table:
            continue
        schema = _fold_identifier(table.args.get("db"), "public")
        name = _fold_identifier(table.this)
        if schema.lower() in _SYSTEM_SCHEMAS:
            raise SqlRejected(
                TABLE_NOT_ALLOWED, f"system catalog {schema}.{name} is not allowed in user SQL"
            )
        if table.args.get("db") is None and name.lower() in cte_names:
            continue
        key = f"{schema}.{name}"
        if key == target_key:
            continue  # e.g. a self-referencing UPDATE ... FROM the same table
        if key not in readable_tables:
            raise SqlRejected(TABLE_NOT_ALLOWED, f"table {key} is not allowed for this connection")


def _strip_returning(tree: exp.Expression) -> exp.Expression:
    """`RETURNING` is always added by the gateway at execution time (R1); a user-supplied one is
    accepted but discarded here so there is exactly one source of truth for it."""
    tree.set("returning", None)
    return tree


def _reject_bad_parameters_any(
    tree: exp.Expression, params: dict[str, object] | None
) -> dict[str, object]:
    declared = {
        placeholder.this
        for placeholder in tree.find_all(exp.Placeholder)
        if isinstance(placeholder.this, str)
    }
    supplied_params = params or {}
    supplied = frozenset(supplied_params.keys())
    if declared != supplied:
        missing = declared - supplied
        extra = supplied - declared
        detail = []
        if missing:
            detail.append(f"missing: {sorted(missing)}")
        if extra:
            detail.append(f"unexpected: {sorted(extra)}")
        raise SqlRejected(PARAMETER_MISMATCH, "parameters do not match: " + "; ".join(detail))
    return dict(supplied_params)


def _reject_too_complex_any(tree: exp.Expression) -> None:
    try:
        depth = _tree_depth(tree)
    except RecursionError:
        raise SqlRejected(
            TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels"
        ) from None
    if depth > MAX_NESTING_DEPTH:
        raise SqlRejected(TOO_COMPLEX, f"statement nesting exceeds {MAX_NESTING_DEPTH} levels")
