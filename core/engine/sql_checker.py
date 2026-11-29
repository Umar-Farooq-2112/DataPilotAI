"""The real `SqlChecker` the Agents API injects into `core/workflows/validate.py` (R12), backed
by the DB gateway's validator with the connection's `allowed_tables` (R14's "the node's
`allowed_tables` from the latest schema snapshot of the agent's connection; a missing snapshot
triggers an inline introspection").

**Decision** (flagged in this spec's "Implemented" section): `core/db_gateway/validator.py`'s
`validate_sql` only accepts `SELECT` (`ValidatedSQL.statement_type: Literal["select"]`) — there is
no real, table-scoped validator for `UPDATE`/`INSERT` yet (SPEC-009 builds `db_write`'s execution
path). So this checker only uses the real table allow-list for `db_read` (`allowed_kinds ==
("select",)`); for `db_write` (`allowed_kinds` containing `update`/`insert`) it falls back to
`DefaultSqlChecker`'s sqlglot-based, kind-only check — the same one `core/workflows/validate.py`
uses by default — so a `db_write` node's SQL is still statically checked for kind and shape, just
not against a table allow-list until SPEC-009.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from core.blocks.base import SqlCheckResult
from core.common.secrets import SecretsStore
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.validator import SqlRejected, validate_sql
from core.workflows.validate import DefaultSqlChecker


@dataclass
class DbGatewaySqlChecker:
    session: AsyncSession
    secrets: SecretsStore
    connection: Connection

    async def check(self, sql: str, *, allowed_kinds: tuple[str, ...]) -> SqlCheckResult:
        if allowed_kinds != ("select",):
            return await DefaultSqlChecker().check(sql, allowed_kinds=allowed_kinds)

        snapshot_row = await db_gateway.get_latest_schema_snapshot(self.session, self.connection.id)
        if snapshot_row is None:
            snapshot_row = await db_gateway.create_schema_snapshot(
                self.session, self.secrets, self.connection
            )
        allowed_tables = db_gateway.allowed_tables_from_row(snapshot_row)
        try:
            validate_sql(sql, allowed_tables=allowed_tables, params=None)
        except SqlRejected as exc:
            # Parameter values aren't known until the step actually runs (they come from the
            # per-step context, not the static definition); `ctx.db.run_select` re-validates with
            # the real params at run time (R14), so a mismatch here is not a validation-time error.
            if exc.code == "parameter_mismatch":
                return SqlCheckResult(ok=True)
            return SqlCheckResult(ok=False, message=exc.message)
        return SqlCheckResult(ok=True)


__all__ = ["DbGatewaySqlChecker"]
