"""The `Connector` protocol (SPEC-005 R1), exactly as declared in `docs/architecture/overview.md`,
plus the shared data types its methods use.

Only `core/connectors` and `core/common/db.py` import `psycopg` (`.importlinter` in
`pyproject.toml`); every other module reaches a customer database only through a `Connector`,
normally via `core/db_gateway`. `core/db_gateway/validator.py` builds the `ValidatedSQL` a
`Connector.run_read` accepts; both modules import these types from here to avoid a layering cycle
(db_gateway depends on connectors, never the reverse).
"""

from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict


class QueryTooExpensive(RuntimeError):
    """Raised by `run_read` when the `EXPLAIN` plan exceeds the configured cost/row limits (R7);
    maps to `422 policy_blocked` / `query_too_expensive`."""

    code = "query_too_expensive"


class QueryTimeout(RuntimeError):
    """Raised by `run_read` when the statement does not finish within the timeout (R7); maps to
    `422 policy_blocked` / `query_timeout`."""

    code = "query_timeout"


class PoolTimeout(RuntimeError):
    """Raised when no pooled connection becomes available within 10s (R5); maps to
    `503 upstream_unavailable`. Defined here (not in `core/connectors/postgres/pool.py`, which
    imports `psycopg`) so callers outside `core/connectors` can catch it without importing
    anything that transitively pulls in `psycopg` (`.importlinter`)."""

    code = "upstream_unavailable"


class NotImplementedYet(RuntimeError):
    """Raised by a connector method whose behavior a later spec fills in (R1).

    `preview_write` and `apply_write` raise `NotImplementedYet("SPEC-009")`;
    `make_practice_copy` raises `NotImplementedYet("SPEC-012")`.
    """

    def __init__(self, spec: str, detail: str = "") -> None:
        self.spec = spec
        message = f"not implemented until {spec}" + (f": {detail}" if detail else "")
        super().__init__(message)


# ---- Schema snapshot (R8) ----------------------------------------------------------------


class ColumnSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    data_type: str
    nullable: bool
    has_default: bool
    is_identity: bool
    is_generated: bool
    comment: str | None = None
    # SPEC-012 R4: the default expression's SQL text (`pg_get_expr`), e.g. `'active'::text` or
    # `nextval('orders_id_seq'::regclass)`; `None` when `has_default` is false. Added here (not a
    # new snapshot version) because it is optional and additive: old stored snapshots simply parse
    # with this field `None`, exactly like any other newly-added optional column.
    default_expr: str | None = None


class PrimaryKeySnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    columns: tuple[str, ...]


class ForeignKeySnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    columns: tuple[str, ...]
    referenced_schema: str
    referenced_table: str
    referenced_columns: tuple[str, ...]
    # None = snapshot taken before this field existed (SPEC-022 R4).
    on_delete: Literal["no_action", "restrict", "cascade", "set_null", "set_default"] | None = None


class UniqueConstraintSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    columns: tuple[str, ...]


class IndexSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    columns: tuple[str, ...]
    is_unique: bool


class CheckConstraintSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    expression: str


def quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_qualified_name(qualified: str) -> str:
    """Double-quotes each part of a `qualified_name`-shaped "schema.table" string, so it survives
    SQL parsing with its original case intact instead of being folded to lowercase the way an
    unquoted identifier is - e.g. AdventureWorks's `HumanResources.Department` must reach Postgres
    as `"HumanResources"."Department"`, or the server resolves it as `humanresources.department`
    and fails with "schema does not exist" (found live running analysis against it). Every place
    that embeds a table (or `entry.table_name`/`rule.table`/`match.table`, which are all this same
    plain unquoted form) into literal SQL text must quote it with this first; plain `qualified_name`
    stays the canonical unquoted form everywhere else (identity, dict keys, display)."""
    schema, sep, name = qualified.partition(".")
    if not sep:
        return quote_ident(schema)
    return f"{quote_ident(schema)}.{quote_ident(name)}"


TableKind = Literal["table", "partitioned_table", "view", "materialized_view"]


class TableSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_name: str
    name: str
    kind: TableKind
    columns: tuple[ColumnSnapshot, ...]
    primary_key: PrimaryKeySnapshot | None = None
    foreign_keys: tuple[ForeignKeySnapshot, ...] = ()
    unique_constraints: tuple[UniqueConstraintSnapshot, ...] = ()
    indexes: tuple[IndexSnapshot, ...] = ()
    check_constraints: tuple[CheckConstraintSnapshot, ...] = ()
    estimated_row_count: int | None = None
    comment: str | None = None

    @property
    def qualified_name(self) -> str:
        return f"{self.schema_name}.{self.name}"


class EnumTypeSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_name: str
    name: str
    labels: tuple[str, ...]


class SchemaSnapshot(BaseModel):
    """`Connector.introspect()`'s result (R8), version 1. Documented in
    `docs/architecture/db-gateway.md`."""

    model_config = ConfigDict(frozen=True)

    version: Literal[1] = 1
    schemas: tuple[str, ...]
    tables: tuple[TableSnapshot, ...]
    enum_types: tuple[EnumTypeSnapshot, ...] = ()

    @property
    def allowed_tables(self) -> frozenset[str]:
        """Every `schema.table` the read login can see (R6's validator argument)."""
        return frozenset(table.qualified_name for table in self.tables)


# ---- Validated SQL, produced by core.db_gateway.validator (R6) ----------------------------


class ValidatedSQL(BaseModel):
    """The validator's accepted output: normalized SQL text (named parameters already in the
    driver's `%(name)s` form), the actual parameter values to bind (never spliced into the
    text), and the tables it references."""

    model_config = ConfigDict(frozen=True)

    normalized_sql: str
    statement_type: Literal["select"]
    params: dict[str, Any]
    referenced_tables: frozenset[str]

    @property
    def param_names(self) -> frozenset[str]:
        return frozenset(self.params.keys())


# ---- Execution limits and results (R7) -----------------------------------------------------


class Limits(BaseModel):
    """Caller-supplied execution limits for `run_read` (R7); `max_plan_cost`,
    `max_plan_rows` and `statement_timeout_ms` normally come straight from settings."""

    model_config = ConfigDict(frozen=True)

    max_rows: int = 500
    max_plan_cost: float
    max_plan_rows: int
    statement_timeout_ms: int


class ColumnMeta(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    type: str
    truncated: bool = False


class ResultSet(BaseModel):
    """`run_read`'s result (R7); values are already JSON-safe (see
    `core/connectors/postgres/serialize.py`)."""

    columns: tuple[ColumnMeta, ...]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: float
    plan_cost: float | None = None


# ---- Validated write SQL, produced by core.db_gateway.validator (SPEC-009 R1) -------------


class ValidatedWriteSQL(BaseModel):
    """`validate_write`'s accepted output: a single `UPDATE` or `INSERT`, `RETURNING` stripped
    (the gateway always adds its own), ready to bind and execute with the write login."""

    model_config = ConfigDict(frozen=True)

    normalized_sql: str
    statement_kind: Literal["update", "insert", "delete"]
    table: str  # "schema.table"
    pk_columns: tuple[str, ...]
    params: dict[str, Any]
    # `None` for an INSERT (there is no before-image to select); for an UPDATE, a
    # `SELECT * FROM <table> WHERE <same predicate>` built from the validated WHERE clause, used
    # by `preview_write`/`apply_write` to fetch before-images with the same parameters (R3).
    select_before_sql: str | None = None
    # An INSERT's explicit column list in order; empty when absent or not an INSERT (SPEC-022).
    insert_columns: tuple[str, ...] = ()

    @property
    def param_names(self) -> frozenset[str]:
        return frozenset(self.params.keys())


# ---- Write preview and apply (SPEC-009 R3/R4/R6) ------------------------------------------


class RuleCheckResult(BaseModel):
    """One confirmed rule evaluated against the preview's affected rows (R4)."""

    model_config = ConfigDict(frozen=True)

    rule_id: str
    rule_type: str
    soft: bool
    ok: bool
    violations_count: int = 0
    sample: tuple[Any, ...] = ()
    message: str = ""


class RowDiff(BaseModel):
    """One affected row's before/after images, keyed by its primary key (R3)."""

    model_config = ConfigDict(frozen=True)

    pk: dict[str, Any]
    before: dict[str, Any] | None  # None for an INSERT
    after: dict[str, Any] | None  # None for a DELETE
    changed_columns: tuple[str, ...] = ()


class WritePreview(BaseModel):
    """`PostgresConnector.preview_write`'s result (R3): always produced inside a rolled-back
    transaction, so it reflects exactly what `apply_write` would do without touching data."""

    model_config = ConfigDict(frozen=True)

    statement_kind: Literal["update", "insert", "delete"]
    table: str
    affected_count: int
    rows: tuple[RowDiff, ...]
    truncated: bool
    key_set_hash: str
    rule_results: tuple[RuleCheckResult, ...] = ()


class WriteResult(BaseModel):
    """`PostgresConnector.apply_write`'s result (R6): the write already committed."""

    model_config = ConfigDict(frozen=True)

    affected_rows: int
    key_set_hash: str
    rows: tuple[RowDiff, ...]


class WriteSupportError(RuntimeError):
    """Raised by `preview_write`/`apply_write` on a server too old for `pg_xact_status` (< 13,
    R3); maps to `409 write_support`."""

    code = "write_support"


class UndoUnsafeWrite(WriteSupportError):
    """Raised when an `UPDATE` returns a row the before-image did not capture (SPEC-022 R12):
    recording it as an insert would let undo delete a row that existed before. Fails closed."""

    code = "forbidden_statement"


class WriteConflict(RuntimeError):
    """Raised by `apply_write` when the affected key set changed between preview and apply and
    the caller must re-evaluate from preview (R6.2)."""

    code = "write_conflict"

    def __init__(self, message: str, *, preview: WritePreview) -> None:
        super().__init__(message)
        self.preview = preview


class WriteRuleViolation(RuntimeError):
    """Raised by `apply_write` when a confirmed non-soft rule fails against the final
    after-state, re-checked inside the same transaction as the write itself (R6.2); the write is
    rolled back. Maps to `policy_blocked`."""

    code = "policy_blocked"

    def __init__(self, message: str, *, rule_results: tuple[RuleCheckResult, ...]) -> None:
        super().__init__(message)
        self.rule_results = rule_results


# `core/connectors` must not import `core/policy` (layering: policy depends on connectors, never
# the other way), so the confirmed-rule checker is injected as a plain callable. The connection
# object is typed `Any` here (it is a live `psycopg.AsyncConnection`, opaque to this module);
# `core/policy/rule_checks.py` is the one real implementation, wired in by
# `core/engine/dbcontext.py`.
RuleChecker = Callable[[Any, "WritePreview"], Awaitable[tuple[RuleCheckResult, ...]]]


@runtime_checkable
class Connector(Protocol):
    """Exactly the protocol in `docs/architecture/overview.md`. All methods are async."""

    kind: str  # "postgres" (v1), "mysql" (v2)

    async def introspect(self) -> SchemaSnapshot: ...

    async def run_read(self, sql: ValidatedSQL, limits: Limits) -> ResultSet: ...

    async def preview_write(  # SPEC-009
        self,
        sql: ValidatedWriteSQL,
        *,
        max_preview_rows: int,
        statement_timeout_ms: int,
        # No default (WS4 Part C item 2): a caller that skips confirmed-rule checking must say
        # so explicitly (`rule_checker=None`), so it can never happen silently.
        rule_checker: RuleChecker | None,
    ) -> WritePreview: ...

    async def apply_write(  # SPEC-009
        self,
        sql: ValidatedWriteSQL,
        *,
        expected_key_set_hash: str,
        statement_timeout_ms: int,
        rule_checker: RuleChecker | None,
        before_commit: Callable[[WriteResult, str], Awaitable[None]] | None = None,
    ) -> WriteResult: ...

    async def make_practice_copy(self) -> "Connector": ...  # SPEC-012
