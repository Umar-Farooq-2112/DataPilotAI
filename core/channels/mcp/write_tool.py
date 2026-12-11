"""Shared write-tool validator and effect computation (SPEC-022 R1, R2, R4).

One function checks a write tool's statements (a single `sql` or an ordered `steps` list) and
returns the tables it touches plus its computed `ToolEffects`. API creation and LLM synthesis both
call it, so the rules cannot drift. Pure: no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from core.channels.mcp.tool_spec import ToolEffects, WriteStep
from core.connectors.base import TableSnapshot, ValidatedWriteSQL
from core.db_gateway.validator import (
    FORBIDDEN_STATEMENT,
    PARAMETER_MISMATCH,
    SqlRejected,
    validate_write,
)

INVALID_STEP_REFERENCE = "invalid_step_reference"
TOO_MANY_STEPS = "too_many_steps"

_CASCADING = frozenset({"cascade", "set_null", "set_default"})


@dataclass(frozen=True)
class ValidatedWriteTool:
    tables: tuple[str, ...]
    effects: ToolEffects


def placeholders(sql: str) -> frozenset[str]:
    return frozenset(
        p.this
        for stmt in sqlglot.parse(sql, dialect="postgres")
        if stmt is not None
        for p in stmt.find_all(exp.Placeholder)
        if isinstance(p.this, str)
    )


def validate_write_tool(
    *,
    sql: str,
    steps: Sequence[WriteStep],
    params_schema: dict[str, object],
    writable_tables: dict[str, tuple[str, ...]],
    readable_tables: frozenset[str],
    tables_by_name: Mapping[str, TableSnapshot],
    max_steps: int,
) -> ValidatedWriteTool:
    statements = list(steps) or [WriteStep(sql=sql)]
    if len(statements) > max_steps:
        raise SqlRejected(TOO_MANY_STEPS, f"a tool may have at most {max_steps} statements")
    properties = params_schema.get("properties", {})
    props = frozenset(properties) if isinstance(properties, dict) else frozenset()

    validated: list[ValidatedWriteSQL] = []
    used: set[str] = set()
    for n, stmt in enumerate(statements, start=1):
        prefix = f"statement {n}: "
        for name, ref in stmt.refs.items():
            if name in props:
                raise SqlRejected(
                    INVALID_STEP_REFERENCE,
                    f"{prefix}ref {name} has the same name as a parameter",
                )
            if ref.step >= n:
                raise SqlRejected(
                    INVALID_STEP_REFERENCE,
                    f"{prefix}ref {name} points at statement {ref.step}, which does not run first",
                )
            if ref.column not in validated[ref.step - 1].pk_columns:
                raise SqlRejected(
                    INVALID_STEP_REFERENCE,
                    f"{prefix}ref {name} column {ref.column} is not a primary key of "
                    f"{validated[ref.step - 1].table}",
                )
        try:
            try:
                names = placeholders(stmt.sql)
            except ParseError as exc:
                raise SqlRejected(
                    FORBIDDEN_STATEMENT, f"the statement does not parse as SQL: {exc}"
                ) from None
            unknown = names - props - stmt.refs.keys()
            if unknown:
                raise SqlRejected(
                    PARAMETER_MISMATCH,
                    f"placeholders {sorted(unknown)} are neither parameters nor refs",
                )
            used |= names
            validated.append(
                validate_write(
                    stmt.sql,
                    writable_tables=writable_tables,
                    readable_tables=readable_tables,
                    params=dict.fromkeys(names),
                    allow_delete=True,
                )
            )
        except SqlRejected as exc:
            raise SqlRejected(exc.code, prefix + exc.message) from None
    if props - used:
        raise SqlRejected(PARAMETER_MISMATCH, f"parameters {sorted(props - used)} are never used")

    tables = tuple(sorted({v.table for v in validated}))
    effects = compute_effects(validated, [s.sql for s in statements], tables_by_name)
    return ValidatedWriteTool(tables=tables, effects=effects)


def compute_effects(
    validated: Sequence[ValidatedWriteSQL],
    sql_texts: Sequence[str],
    tables_by_name: Mapping[str, TableSnapshot],
) -> ToolEffects:
    multi_row = any(_is_multi_row(v, t) for v, t in zip(validated, sql_texts, strict=True))
    cascades: set[str] = set()
    for v in validated:
        if v.statement_kind == "delete":
            # visited starts empty so a self-referencing cascading FK lists the table itself.
            _collect_cascades(v.table, tables_by_name, set(), cascades)
    return ToolEffects(
        kinds=tuple(sorted({v.statement_kind for v in validated})),
        tables_written=tuple(sorted({v.table for v in validated})),
        multi_statement=len(validated) > 1,
        multi_row=multi_row,
        cascades_to=tuple(sorted(cascades)),
        undo="partial" if cascades else "full",
    )


def _collect_cascades(
    parent: str, tables: Mapping[str, TableSnapshot], visited: set[str], out: set[str]
) -> None:
    for name, table in tables.items():
        if name in visited:
            continue
        for fk in table.foreign_keys:
            if f"{fk.referenced_schema}.{fk.referenced_table}" != parent:
                continue
            # on_delete None = snapshot predates the field: unknown, so assume it cascades.
            if fk.on_delete is None or fk.on_delete in _CASCADING:
                visited.add(name)
                out.add(name)
                _collect_cascades(name, tables, visited, out)
                break


def _is_multi_row(v: ValidatedWriteSQL, sql_text: str) -> bool:
    tree = sqlglot.parse_one(sql_text, dialect="postgres")
    if isinstance(tree, exp.Insert):
        values = tree.expression
        return not (isinstance(values, exp.Values) and len(values.expressions) == 1)
    where = tree.args.get("where")
    if where is None:
        return True
    pinned: set[str] = set()
    conjuncts = [where.this]
    while conjuncts:
        node = conjuncts.pop()
        if isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.And):
            conjuncts += [node.this, node.expression]
        elif isinstance(node, exp.EQ):
            for col, other in ((node.this, node.expression), (node.expression, node.this)):
                if isinstance(col, exp.Column) and isinstance(other, exp.Placeholder):
                    pinned.add(col.name)
    return not set(v.pk_columns) <= pinned
