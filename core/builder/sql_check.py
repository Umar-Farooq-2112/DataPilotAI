"""A real, table-scoped `SqlChecker` (`core.workflows.validate`'s injectable protocol) for the
builder's internal engine nodes (`core/builder/nodes.py`), built from a `SchemaSnapshot` already
fetched through `ctx.db`.

**Decision** (flagged in this spec's "Implemented" section): this does not reuse
`core.db_gateway.validator.validate_sql`/`validate_write`, even though `core.builder` itself is free
to import `core.db_gateway` (the import-linter contract only names `core.workflows`/`core.blocks`/
`core.triggers` as forbidden sources). These internal nodes are registered through
`core.blocks.registry` (`core.blocks.registry -> core.builder.nodes`), which makes *that* import
chain transitively reach `core.blocks` regardless of which unrestricted package introduces the
`core.db_gateway` edge - import-linter's "forbidden" contracts are transitive, so
`core.builder.nodes -> core.db_gateway.*` still breaks the "workflow schema/nodes never talk to a
database or a model directly" contract once `core.blocks.registry` imports `core.builder.nodes`.
So this module re-implements the two checks that matter here (every referenced table is in
`allowed_tables`; the statement is exactly one `SELECT`/`UPDATE`/`INSERT`, never `DELETE` or DDL)
directly with `sqlglot`, a general-purpose, already-approved dependency with no database or model
access of its own.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
import sqlglot.expressions as sge

from core.blocks.base import SqlCheckResult
from core.connectors.base import SchemaSnapshot

_KIND_BY_KLASS: dict[type, str] = {sge.Select: "select", sge.Update: "update", sge.Insert: "insert"}


@dataclass
class SnapshotSqlChecker:
    snapshot: SchemaSnapshot

    async def check(self, sql: str, *, allowed_kinds: tuple[str, ...]) -> SqlCheckResult:
        try:
            statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
        except Exception as exc:  # noqa: BLE001 - sqlglot raises various parser errors
            return SqlCheckResult(ok=False, message=f"could not parse SQL: {exc}")
        if len(statements) != 1:
            return SqlCheckResult(ok=False, message="exactly one SQL statement is required")
        stmt = statements[0]

        kind = next((v for k, v in _KIND_BY_KLASS.items() if isinstance(stmt, k)), None)
        if kind is None:
            return SqlCheckResult(ok=False, message="unsupported or unrecognized SQL statement")
        if kind not in allowed_kinds:
            return SqlCheckResult(
                ok=False, message=f"{kind.upper()} is not allowed here (allowed: {allowed_kinds})"
            )

        allowed_tables = self.snapshot.allowed_tables
        for table_ref in stmt.find_all(sge.Table):
            schema = table_ref.db or "public"
            qualified = f"{schema}.{table_ref.name}"
            if qualified not in allowed_tables:
                return SqlCheckResult(
                    ok=False, message=f"table {qualified!r} is not in this connection's schema"
                )
        return SqlCheckResult(ok=True)


__all__ = ["SnapshotSqlChecker"]
