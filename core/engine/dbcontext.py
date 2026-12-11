"""`ctx.db` (R15): the `db_read`/`db_write` nodes' only path to a customer database, going through
`core/db_gateway`/`core/connectors` exactly like the connections query console (SPEC-005), plus
the write path (SPEC-009 R2/R3/R4/R6/R7): propose (validate+preview+policy), apply (exactly-once,
inside `ctx.side_effect`), and crash reconciliation via `pg_xact_status`.

A missing schema snapshot triggers one inline introspection + store, matching R14's instruction
for `db_read` ("a missing snapshot triggers an inline introspection").
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.models import KnowledgeItem
from core.common.ids import new_id
from core.common.secrets import SecretsStore
from core.common.settings import Settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.connectors.base import Limits as ReadLimits
from core.connectors.base import (
    PoolTimeout,
    QueryTimeout,
    QueryTooExpensive,
    ResultSet,
    SchemaSnapshot,
    ValidatedWriteSQL,
    WriteConflict,
    WritePreview,
    WriteRuleViolation,
    WriteSupportError,
)
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.models import UndoLogEntry
from core.db_gateway.validator import SqlRejected, validate_sql, validate_write
from core.engine.errors import PolicyBlocked, RetryableError
from core.engine.models import Run, SideEffect
from core.engine.sideeffects import Done, NotDone, ReconcileResult, Unknown
from core.observability import metrics
from core.observability.tracing import db_query_span
from core.policy.approvals import create_approval as _create_approval_row
from core.policy.approvals import create_auto_approval as _create_auto_approval_row
from core.policy.approvals import get_approval as _get_approval_row
from core.policy.approvals import mark_superseded as _mark_superseded
from core.policy.faults import maybe_trigger
from core.policy.models import Approval, Decision, PolicyContext, PolicyRule, ProposedAction
from core.policy.rule_checks import ConfirmedRule, preview_rule_checker
from core.policy.rules import DEFAULT_RULES, evaluate_all

XACT_STATUS_POLL_SECONDS = 1.0
XACT_STATUS_MAX_WAIT_SECONDS = 10.0


def apply_auto_apply_writes_override(decision: Decision, auto_apply_writes: bool) -> Decision:
    """`settings.auto_apply_writes`: an "approve" result skips the human-approval pause and
    applies immediately. "block" is never touched - it's a hard safety stop (DELETE/DDL, over the
    hard row limit, a non-soft confirmed rule violation), not a queue a human clears."""
    if auto_apply_writes and decision.result == "approve":
        return decision.model_copy(update={"result": "allow"})
    return decision


@dataclass(frozen=True)
class WriteProposal:
    """`propose_write`'s result (R2/R3): the policy decision plus everything needed to apply
    (or re-propose) the write."""

    decision: Decision
    validated: ValidatedWriteSQL
    preview: WritePreview


def write_approval_action(proposal: WriteProposal) -> dict[str, Any]:
    v = proposal.validated
    return {
        "kind": "db_write",
        "sql": v.normalized_sql,
        "statement_kind": v.statement_kind,
        "table": v.table,
        "pk_columns": list(v.pk_columns),
        "insert_columns": list(v.insert_columns),
        "params": v.params,
        "select_before_sql": v.select_before_sql,
        "policy_reasons": [r.model_dump(mode="json") for r in proposal.decision.reasons],
    }


@dataclass
class EngineDbContext:
    """Bound to one run's connection for the duration of a `db_read`/`db_write` step.

    `practice_connector` (SPEC-012 R6): when set, every read and write this step makes is
    redirected to the practice scratch database instead of `connection`'s real one, for every
    step except `_practice_prepare` itself (which still needs the real, read-only connection to
    build the copy). `connection` stays set to the real source connection throughout a practice
    run regardless, so policy bookkeeping (`connection_id`, schema-snapshot caching key) is
    unaffected; only the physical connector used to execute SQL changes.
    """

    session: AsyncSession
    secrets: SecretsStore
    settings: Settings
    connection: Connection | None
    session_factory: async_sessionmaker[Any]
    run_id: str
    step_id: str
    agent_id: str | None = None
    # Typed `Any`, not `PostgresConnector`: this module must never import
    # `core.connectors.postgres.connector` itself (`.importlinter`'s "psycopg only in
    # core.connectors and core.common.db" forbids it transitively); the caller (`core/engine/
    # runner.py`, via `core.db_gateway.gateway.practice_scratch_connector`) builds it.
    practice_connector: Any | None = None

    async def _effective_connector(self) -> Any:
        if self.practice_connector is not None:
            return self.practice_connector
        assert self.connection is not None, "no connection configured for this run"
        return await db_gateway.build_connector(self.secrets, self.connection)

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        if self.practice_connector is not None:
            allowed_tables = (await self.practice_connector.introspect()).allowed_tables
        else:
            assert self.connection is not None, "no connection configured for this run"
            snapshot_row = await db_gateway.get_latest_schema_snapshot(
                self.session, self.connection.id
            )
            if snapshot_row is None:
                snapshot_row = await db_gateway.create_schema_snapshot(
                    self.session, self.secrets, self.connection
                )
            allowed_tables = db_gateway.allowed_tables_from_row(snapshot_row)

        try:
            validated = validate_sql(sql, allowed_tables=allowed_tables, params=params)
        except SqlRejected as exc:
            raise PolicyBlocked(exc.message, code=exc.code) from exc

        connector = await self._effective_connector()
        limits = ReadLimits(
            max_rows=max_rows,
            max_plan_cost=self.settings.db_max_plan_cost,
            max_plan_rows=self.settings.db_max_plan_rows,
            statement_timeout_ms=min(timeout_s * 1000, self.settings.db_statement_timeout_ms),
        )
        sql_hash = hashlib.sha256(validated.normalized_sql.encode("utf-8")).hexdigest()
        with db_query_span(sql_hash=sql_hash, tables=tuple(sorted(validated.referenced_tables))):
            start = time.monotonic()
            try:
                result: ResultSet = await connector.run_read(validated, limits)
            except QueryTooExpensive as exc:
                metrics.db_queries_total.add(1, {"outcome": "blocked"})
                raise PolicyBlocked(str(exc), code="query_too_expensive") from exc
            except QueryTimeout as exc:
                metrics.db_queries_total.add(1, {"outcome": "blocked"})
                raise PolicyBlocked(str(exc), code="query_timeout") from exc
            except PoolTimeout as exc:
                metrics.db_queries_total.add(1, {"outcome": "error"})
                raise RetryableError(str(exc), code="upstream_unavailable") from exc
            metrics.db_queries_total.add(1, {"outcome": "ok"})
            metrics.db_query_duration_seconds.record(time.monotonic() - start)
            return result

    async def get_schema_snapshot(self) -> tuple[str, str, SchemaSnapshot]:
        """SPEC-008 R1's `kb_snapshot` node: introspects (reusing the latest row if the content
        hash is unchanged, same as the connections API's schema-snapshot endpoint) and returns
        `(snapshot_id, content_hash, parsed_snapshot)`."""
        assert self.connection is not None, "no connection configured for this run"
        row = await db_gateway.create_schema_snapshot(self.session, self.secrets, self.connection)
        return row.id, row.content_hash, SchemaSnapshot.model_validate(row.snapshot)

    # ---- write path (SPEC-009) -------------------------------------------------------------

    async def _schema_snapshot(self) -> SchemaSnapshot:
        if self.practice_connector is not None:
            snapshot: SchemaSnapshot = await self.practice_connector.introspect()
            return snapshot
        assert self.connection is not None
        snapshot_row = await db_gateway.get_latest_schema_snapshot(self.session, self.connection.id)
        if snapshot_row is None:
            snapshot_row = await db_gateway.create_schema_snapshot(
                self.session, self.secrets, self.connection
            )
        return SchemaSnapshot.model_validate(snapshot_row.snapshot)

    async def _confirmed_rules(self, table: str) -> list[ConfirmedRule]:
        assert self.connection is not None
        result = await self.session.execute(
            tenant_select(KnowledgeItem).where(
                KnowledgeItem.connection_id == self.connection.id,
                KnowledgeItem.kind == "rule",
                KnowledgeItem.status == "confirmed",
            )
        )
        rules = []
        for item in result.scalars().all():
            body = item.body
            rules.append(
                ConfirmedRule(
                    id=item.id,
                    rule_type=body["type"],
                    table=body["table"],
                    columns=body.get("columns", []),
                    params=body.get("params", {}),
                    soft=bool(body.get("soft", False)),
                )
            )
        _ = table  # filtering by table happens inside run_confirmed_rule_checks
        return rules

    async def propose_write(
        self,
        sql: str,
        params: dict[str, object],
        *,
        node_approval_mode: str,
        allowed_tables: frozenset[str] | None = None,
        rules: Sequence[PolicyRule] | None = None,
        allow_delete: bool = False,
    ) -> WriteProposal:
        """R1 (validate) + R3 (preview, rolled back) + R4 (confirmed rules) + R2 (policy).

        `allowed_tables` (SPEC-013 R6/R7): when given, restricts both the writable and the
        readable table sets to this subset of the connection's schema before validation, instead
        of the connection's full schema - the MCP write path (`core/blocks/mcp_write.py`) passes
        the calling endpoint's table scope here so an MCP write tool can never reach a table
        outside the endpoint, even one the connection's write login could otherwise reach.
        `rules` (SPEC-022 R8): the rule set for this proposal (`None` -> `DEFAULT_RULES`; the MCP
        path passes `MCP_WRITE_RULES`). `allow_delete` lets the validator accept DELETE (MCP only).
        """
        if self.connection is None:
            raise PolicyBlocked("no connection configured for this run", code="no_connection")

        snapshot = await self._schema_snapshot()
        # shortcut: introspection runs through the read login (SPEC-005), so "writable" here
        # means "has a primary key and is visible to this connection" rather than a true
        # write-grant check against the write login; ReadOnlyByDefault/has_write_login still
        # gates whether writes are allowed at all for this connection.
        writable_tables = {
            t.qualified_name: (t.primary_key.columns if t.primary_key else ())
            for t in snapshot.tables
        }
        readable_tables = snapshot.allowed_tables
        if allowed_tables is not None:
            writable_tables = {
                table: pk for table, pk in writable_tables.items() if table in allowed_tables
            }
            readable_tables = readable_tables & allowed_tables

        try:
            validated = validate_write(
                sql,
                writable_tables=writable_tables,
                readable_tables=readable_tables,
                params=params,
                allow_delete=allow_delete,
            )
        except SqlRejected as exc:
            raise PolicyBlocked(exc.message, code=exc.code) from exc

        connector = await self._effective_connector()
        confirmed_rules = await self._confirmed_rules(validated.table)
        rule_checker = partial(preview_rule_checker, confirmed_rules=confirmed_rules)
        try:
            preview = await connector.preview_write(
                validated,
                max_preview_rows=self.settings.write_preview_max_rows,
                statement_timeout_ms=self.settings.db_statement_timeout_ms,
                rule_checker=rule_checker,
            )
        except WriteSupportError as exc:
            raise PolicyBlocked(str(exc), code="write_support") from exc

        action = ProposedAction(
            kind="db_write",
            details={
                "statement_kind": validated.statement_kind,
                "affected_count": preview.affected_count,
                "rule_results": [r.model_dump() for r in preview.rule_results],
            },
        )
        policy_ctx = PolicyContext(
            connection_id=self.connection.id,
            has_write_login=(
                True
                if self.practice_connector is not None
                else self.connection.write_secret_ref is not None
            ),
            workflow_has_db_write=True,
            node_approval_mode=node_approval_mode,
            settings={
                "write_row_limit_approve": self.settings.write_row_limit_approve,
                "write_row_limit_block": self.settings.write_row_limit_block,
                "mcp_write_row_limit": self.settings.mcp_write_row_limit,
            },
        )
        decision = await evaluate_all(
            action, policy_ctx, rules=DEFAULT_RULES if rules is None else rules
        )
        decision = apply_auto_apply_writes_override(decision, self.settings.auto_apply_writes)
        return WriteProposal(decision=decision, validated=validated, preview=preview)

    async def written_keys(self) -> list[dict[str, Any]]:
        """SPEC-022 R7: primary keys of the rows this step wrote, in write order."""
        result = await self.session.execute(
            tenant_select(UndoLogEntry)
            .where(UndoLogEntry.step_id == self.step_id)
            .order_by(UndoLogEntry.id)
        )
        return [e.primary_key for e in result.scalars().all()]

    async def create_auto_write_approval(self, *, proposal: WriteProposal) -> Approval:
        """SPEC-012 R6: practice mode never waits for a human; the `approvals` row is created
        already `approved`, `decided_by='system:practice'`, so the report can still say "this
        would have required approval" (R7)."""
        action = write_approval_action(proposal)
        return await _create_auto_approval_row(
            self.session,
            run_id=self.run_id,
            step_id=self.step_id,
            action=action,
            preview=proposal.preview.model_dump(mode="json"),
        )

    async def create_auto_manual_approval(self, *, message: str) -> Approval:
        return await _create_auto_approval_row(
            self.session,
            run_id=self.run_id,
            step_id=self.step_id,
            action={"kind": "manual_approval", "message": message},
            preview={},
        )

    async def create_practice_copy(
        self,
        *,
        sql_statements: list[str],
        max_tables: int,
        max_rows_per_table: int,
        max_rows_total: int,
        large_table_policy: str,
    ) -> dict[str, Any]:
        """R2-R5/R9: the `_practice_prepare` node's only path to the database — it never imports
        `core.connectors`/`core.db_gateway` itself (nodes never talk to the database directly).
        Builds a read-only connector (R9: the write secret is never requested), selects the
        tables (R3), and copies them into a fresh scratch database (R4/R5)."""
        assert self.connection is not None, "no connection configured for this run"
        running = (
            await self.session.execute(
                select(func.count(Run.id)).where(
                    Run.mode == "practice", Run.status == "running", Run.id != self.run_id
                )
            )
        ).scalar_one()
        if running >= self.settings.practice_max_concurrent:
            raise RetryableError(
                f"{running} practice runs already running (max "
                f"{self.settings.practice_max_concurrent}); waiting for a slot",
                code="practice_at_capacity",
            )
        confirmed_rules = await self._confirmed_rules("")
        copy = await db_gateway.create_practice_copy(
            self.secrets,
            self.settings,
            self.connection,
            sql_statements=sql_statements,
            confirmed_rules=confirmed_rules,
            max_tables=max_tables,
            max_rows_per_table=max_rows_per_table,
            max_rows_total=max_rows_total,
            large_table_policy=large_table_policy,
            run_id=self.run_id,
        )
        return {
            "database_name": copy.database_name,
            "tables": list(copy.tables),
            "table_stats": [dataclasses.asdict(s) for s in copy.table_stats],
            "warnings": [dataclasses.asdict(w) for w in copy.warnings],
            "total_rows": copy.total_rows,
        }

    async def create_write_approval(
        self, *, proposal: WriteProposal, timeout_seconds: int
    ) -> Approval:
        action = write_approval_action(proposal)
        return await _create_approval_row(
            self.session,
            run_id=self.run_id,
            step_id=self.step_id,
            action=action,
            preview=proposal.preview.model_dump(mode="json"),
            timeout_seconds=timeout_seconds,
        )

    async def get_approval(self, approval_id: str) -> Approval:
        return await _get_approval_row(self.session, approval_id)

    async def mark_approval_superseded(self, approval_id: str) -> None:
        await _mark_superseded(self.session, approval_id)

    async def reevaluate_write(
        self,
        validated: ValidatedWriteSQL,
        preview: WritePreview,
        *,
        node_approval_mode: str,
        rules: Sequence[PolicyRule] | None = None,
    ) -> Decision:
        """R6.2: re-runs the policy decision against a fresh preview (the affected rows changed
        between the original preview and apply)."""
        assert self.connection is not None
        action = ProposedAction(
            kind="db_write",
            details={
                "statement_kind": validated.statement_kind,
                "affected_count": preview.affected_count,
                "rule_results": [r.model_dump() for r in preview.rule_results],
            },
        )
        policy_ctx = PolicyContext(
            connection_id=self.connection.id,
            has_write_login=self.connection.write_secret_ref is not None,
            workflow_has_db_write=True,
            node_approval_mode=node_approval_mode,
            settings={
                "write_row_limit_approve": self.settings.write_row_limit_approve,
                "write_row_limit_block": self.settings.write_row_limit_block,
                "mcp_write_row_limit": self.settings.mcp_write_row_limit,
            },
        )
        return await evaluate_all(
            action, policy_ctx, rules=DEFAULT_RULES if rules is None else rules
        )

    async def create_manual_approval(self, *, message: str, timeout_seconds: int) -> Approval:
        """The `approval` node (R5/R9): no SQL, no preview, just a yes/no for a person."""
        return await _create_approval_row(
            self.session,
            run_id=self.run_id,
            step_id=self.step_id,
            action={"kind": "manual_approval", "message": message},
            preview={},
            timeout_seconds=timeout_seconds,
        )

    @staticmethod
    def validated_from_approval(approval: Approval) -> tuple[ValidatedWriteSQL, WritePreview]:
        action = approval.action
        validated = ValidatedWriteSQL(
            normalized_sql=action["sql"],
            statement_kind=action["statement_kind"],
            table=action["table"],
            pk_columns=tuple(action["pk_columns"]),
            params=action["params"],
            select_before_sql=action.get("select_before_sql"),
            insert_columns=tuple(action.get("insert_columns", ())),
        )
        preview = WritePreview.model_validate(approval.preview)
        return validated, preview

    async def apply_write(
        self, validated: ValidatedWriteSQL, preview: WritePreview
    ) -> dict[str, Any]:
        """R6: applies `validated`, re-checking the affected key set and confirmed rules inside
        the same transaction. Must be called from inside `ctx.side_effect`'s `fn` (exactly-once);
        `before_commit` writes `undo_log` and marks the side-effect row "committing" with the
        customer transaction's `xid8`, in its own committed transaction, before the customer
        transaction itself commits (R6.3/R6.4)."""
        assert self.connection is not None
        connector = await self._effective_connector()
        confirmed_rules = await self._confirmed_rules(validated.table)
        rule_checker = partial(preview_rule_checker, confirmed_rules=confirmed_rules)
        connection_id = self.connection.id

        async def before_commit(result: Any, xid8: str) -> None:
            async with self.session_factory() as platform_session:
                tenant_id = get_tenant_id()
                applied_at = datetime.now(UTC)
                for row in result.rows:
                    platform_session.add(
                        UndoLogEntry(
                            id=new_id("und"),
                            tenant_id=tenant_id,
                            step_id=self.step_id,
                            connection_id=connection_id,
                            table_name=validated.table,
                            primary_key=row.pk,
                            before=row.before,
                            after=row.after,
                            applied_at=applied_at,
                        )
                    )
                side_effect_row = (
                    (
                        await platform_session.execute(
                            select(SideEffect).where(
                                SideEffect.step_id == self.step_id,
                                SideEffect.kind == "db_write",
                                SideEffect.status == "started",
                            )
                        )
                    )
                    .scalars()
                    .first()
                )
                if side_effect_row is not None:
                    side_effect_row.result = {
                        "phase": "committing",
                        "xid8": xid8,
                        "connection_id": connection_id,
                    }
                await platform_session.commit()

        try:
            result = await connector.apply_write(
                validated,
                expected_key_set_hash=preview.key_set_hash,
                statement_timeout_ms=self.settings.db_statement_timeout_ms,
                rule_checker=rule_checker,
                before_commit=before_commit,
            )
        except WriteConflict as exc:
            return {"conflict": True, "preview": exc.preview.model_dump(mode="json")}
        except WriteRuleViolation as exc:
            raise PolicyBlocked(str(exc), code="policy_blocked") from exc

        maybe_trigger("before_done_marker")
        return {
            "affected_rows": result.affected_rows,
            "key_set_hash": result.key_set_hash,
            "undo_step_id": self.step_id,
        }

    async def reconcile_write(self, side_effect: SideEffect) -> ReconcileResult:
        """R7: called by `ctx.side_effect` when a previous attempt's `started` marker is found.
        `NotDone` only once we are sure the customer transaction never got far enough to need
        checking (no "committing" phase recorded) or was `aborted`; `Unknown` fails the step with
        `side_effect_unknown` rather than ever repeating the write."""
        assert self.connection is not None
        payload = side_effect.result or {}
        if payload.get("phase") != "committing":
            return NotDone()  # died before R6.4; nothing customer-side could have happened yet

        xid8 = payload["xid8"]
        connector = await self._effective_connector()
        waited = 0.0
        while True:
            status = await connector.xact_status(xid8)
            if status == "committed":
                return Done(
                    {
                        "affected_rows": None,  # the caller re-derives this from undo_log on read
                        "key_set_hash": None,
                        "undo_step_id": self.step_id,
                        "reconciled": True,
                    }
                )
            if status == "aborted":
                async with self.session_factory() as platform_session:
                    await platform_session.execute(
                        delete(UndoLogEntry).where(UndoLogEntry.step_id == self.step_id)
                    )
                    await platform_session.commit()
                return NotDone()
            if status == "in progress" and waited < XACT_STATUS_MAX_WAIT_SECONDS:
                await asyncio.sleep(XACT_STATUS_POLL_SECONDS)
                waited += XACT_STATUS_POLL_SECONDS
                continue
            return Unknown()  # NULL (too old) or still "in progress" after the wait budget

    async def send_notification(
        self,
        *,
        channel_type: str,
        channel_id: str | None,
        to: list[str] | None,
        title: str,
        message: str,
        idem_key: str,
    ) -> dict[str, Any]:
        """The `notify` node's one path to a notification channel (SPEC-010 R5): called from
        inside `ctx.side_effect`'s `fn`, exactly like `apply_write` is for `db_write`."""
        from core.notifications.service import send_and_record

        return await send_and_record(
            self.session_factory,
            tenant_id=get_tenant_id(),
            secrets=self.secrets,
            settings=self.settings,
            channel_type=channel_type,
            channel_id=channel_id,
            to=to,
            title=title,
            message=message,
            run_id=self.run_id,
            agent_id=self.agent_id,
            idem_key=idem_key,
        )

    async def reconcile_notify(self, side_effect: SideEffect) -> ReconcileResult:
        """SPEC-010 R5's reconciler: look up the `notifications` row by `idem_key` (the same
        fingerprint `ctx.side_effect` was called with); present and `sent`/`unread` -> `Done`,
        absent -> `NotDone` (`fn` genuinely never ran)."""
        from core.notifications.service import reconcile_notify as _reconcile

        result = await _reconcile(self.session_factory, idem_key=side_effect.idem_key)
        if result is None:
            return NotDone()
        return Done(result)


__all__ = ["EngineDbContext", "WriteProposal", "write_approval_action"]
