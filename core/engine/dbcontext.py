"""`ctx.db` (R15): the `db_read` node's only path to a customer database, going through
`core/db_gateway`/`core/connectors` exactly like the connections query console (SPEC-005).

A missing schema snapshot triggers one inline introspection + store, matching R14's instruction
for `db_read` ("a missing snapshot triggers an inline introspection").
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from core.common.secrets import SecretsStore
from core.common.settings import Settings
from core.connectors.base import (
    Limits,
    PoolTimeout,
    QueryTimeout,
    QueryTooExpensive,
    ResultSet,
    SchemaSnapshot,
)
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.validator import SqlRejected, validate_sql
from core.engine.errors import PolicyBlocked, RetryableError


@dataclass
class EngineDbContext:
    """Bound to one run's connection for the duration of a `db_read` step."""

    session: AsyncSession
    secrets: SecretsStore
    settings: Settings
    connection: Connection

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        snapshot_row = await db_gateway.get_latest_schema_snapshot(self.session, self.connection.id)
        if snapshot_row is None:
            snapshot_row = await db_gateway.create_schema_snapshot(
                self.session, self.secrets, self.connection
            )
        allowed_tables = db_gateway.allowed_tables_from_row(snapshot_row)

        try:
            validated = validate_sql(sql, allowed_tables=allowed_tables, params=params)
        except SqlRejected as exc:
            raise PolicyBlocked(exc.message, code=exc.code) from exc

        connector = await db_gateway.build_connector(self.secrets, self.connection)
        limits = Limits(
            max_rows=max_rows,
            max_plan_cost=self.settings.db_max_plan_cost,
            max_plan_rows=self.settings.db_max_plan_rows,
            statement_timeout_ms=min(timeout_s * 1000, self.settings.db_statement_timeout_ms),
        )
        try:
            return await connector.run_read(validated, limits)
        except QueryTooExpensive as exc:
            raise PolicyBlocked(str(exc), code="query_too_expensive") from exc
        except QueryTimeout as exc:
            raise PolicyBlocked(str(exc), code="query_timeout") from exc
        except PoolTimeout as exc:
            raise RetryableError(str(exc), code="upstream_unavailable") from exc

    async def get_schema_snapshot(self) -> tuple[str, str, SchemaSnapshot]:
        """SPEC-008 R1's `kb_snapshot` node: introspects (reusing the latest row if the content
        hash is unchanged, same as the connections API's schema-snapshot endpoint) and returns
        `(snapshot_id, content_hash, parsed_snapshot)`."""
        row = await db_gateway.create_schema_snapshot(self.session, self.secrets, self.connection)
        return row.id, row.content_hash, SchemaSnapshot.model_validate(row.snapshot)


__all__ = ["EngineDbContext"]
