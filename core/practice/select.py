"""Table selection for a practice copy (R3): every table referenced by the workflow's `db_read`
and `db_write` SQL (parsed with `sqlglot`, same dialect as `core/db_gateway/validator.py`), plus
the closure over declared foreign keys up to depth 2, plus the tables referenced by confirmed
rules touching any selected table; capped at `max_tables`.

Pure and DB-free: takes an already-fetched `SchemaSnapshot` and a list of `ConfirmedRule`s, so it
is fully unit-testable without a database.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.policy.rule_checks import ConfirmedRule

DEFAULT_FK_DEPTH = 2


class TableLimitExceeded(RuntimeError):
    """R3: raised with the full list of tables that would be copied when it exceeds
    `PRACTICE_MAX_TABLES`."""

    def __init__(self, tables: frozenset[str], limit: int) -> None:
        self.tables = tuple(sorted(tables))
        self.limit = limit
        super().__init__(
            f"the practice copy would need {len(tables)} tables, over the limit of {limit}: "
            + ", ".join(self.tables)
        )


def _fold_identifier(identifier: exp.Identifier | None, default: str = "") -> str:
    if identifier is None:
        return default
    value = str(identifier.this)
    return value if identifier.quoted else value.lower()


def tables_referenced_by_sql(sql_text: str) -> frozenset[str]:
    """Every `schema.table` a single SQL statement references, best-effort: a statement that
    fails to parse (shouldn't happen for SQL already accepted by `core/db_gateway/validator.py`,
    but this module is also exercised directly in tests) contributes no tables rather than
    raising, since table selection must never be the reason a practice run fails."""
    try:
        statements = sqlglot.parse(sql_text, dialect="postgres")
    except Exception:  # noqa: BLE001 - best-effort extraction, never fatal (see above)
        return frozenset()
    tables: set[str] = set()
    for statement in statements:
        if statement is None:
            continue
        for table in statement.find_all(exp.Table):
            if not isinstance(table.this, exp.Identifier):
                continue  # a table-valued function call, not a real table reference
            schema = _fold_identifier(table.args.get("db"), "public")
            name = _fold_identifier(table.this)
            tables.add(f"{schema}.{name}")
    return frozenset(tables)


def _fk_neighbors(table: str, by_name: dict[str, TableSnapshot]) -> set[str]:
    neighbors: set[str] = set()
    entry = by_name.get(table)
    if entry is not None:
        for fk in entry.foreign_keys:
            neighbors.add(f"{fk.referenced_schema}.{fk.referenced_table}")
    for other in by_name.values():
        for fk in other.foreign_keys:
            if f"{fk.referenced_schema}.{fk.referenced_table}" == table:
                neighbors.add(other.qualified_name)
    return neighbors


def fk_closure(seed: frozenset[str], snapshot: SchemaSnapshot, *, depth: int) -> frozenset[str]:
    by_name = {t.qualified_name: t for t in snapshot.tables}
    result: set[str] = set(seed)
    frontier: set[str] = set(seed)
    for _ in range(depth):
        next_frontier: set[str] = set()
        for table in frontier:
            next_frontier |= _fk_neighbors(table, by_name)
        next_frontier -= result
        if not next_frontier:
            break
        result |= next_frontier
        frontier = next_frontier
    return frozenset(result)


def _rule_param_tables(rule: ConfirmedRule) -> set[str]:
    """Mirrors `core/policy/rule_checks._touches`'s convention for the other tables a rule's
    `params` can reference (`left`/`right`/`target`/`history`/`via` hops)."""
    tables: set[str] = set()
    for key in ("left", "right", "target", "history"):
        ref = rule.params.get(key)
        if isinstance(ref, dict) and "table" in ref:
            tables.add(ref["table"])
    for hop in rule.params.get("via", []) or []:
        for side in ("from", "to"):
            ref = hop.get(side)
            if isinstance(ref, dict) and "table" in ref:
                tables.add(ref["table"])
    return tables


def rule_tables(selected: frozenset[str], confirmed_rules: list[ConfirmedRule]) -> frozenset[str]:
    """The history/related tables a confirmed rule touching an already-selected table refers to
    (R3's "history and related tables referenced by confirmed rules touching them")."""
    extra: set[str] = set()
    for rule in confirmed_rules:
        if rule.table in selected or _rule_param_tables(rule) & selected:
            extra.add(rule.table)
            extra |= _rule_param_tables(rule)
    return frozenset(extra)


@dataclass(frozen=True)
class TableSelection:
    tables: tuple[str, ...]


def select_tables(
    *,
    sql_statements: list[str],
    snapshot: SchemaSnapshot,
    confirmed_rules: list[ConfirmedRule] | None = None,
    max_tables: int,
    fk_depth: int = DEFAULT_FK_DEPTH,
) -> TableSelection:
    seed = frozenset().union(*(tables_referenced_by_sql(sql) for sql in sql_statements)) if (
        sql_statements
    ) else frozenset()
    closed = fk_closure(seed, snapshot, depth=fk_depth)
    closed = closed | rule_tables(closed, confirmed_rules or [])
    # tables referenced only by rule params might themselves need their own FK neighbors; one more
    # (bounded) closure pass over the enlarged set keeps referential integrity for those too.
    closed = fk_closure(closed, snapshot, depth=fk_depth)
    if len(closed) > max_tables:
        raise TableLimitExceeded(closed, max_tables)
    return TableSelection(tables=tuple(sorted(closed)))


__all__ = [
    "DEFAULT_FK_DEPTH",
    "TableLimitExceeded",
    "TableSelection",
    "tables_referenced_by_sql",
    "fk_closure",
    "rule_tables",
    "select_tables",
]
