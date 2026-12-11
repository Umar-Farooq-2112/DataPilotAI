"""Unit tests for `apply_auto_apply_writes_override` (the `auto_apply_writes` setting): an
"approve" policy decision auto-applies when the flag is set, but "block"/"allow" are untouched."""

from __future__ import annotations

from core.engine.dbcontext import apply_auto_apply_writes_override
from core.policy.models import Decision, Reason


def test_approve_becomes_allow_when_auto_apply_writes_is_set() -> None:
    decision = Decision(
        result="approve", reasons=(Reason(rule="RowLimit", code="row_limit_approve", message="x"),)
    )
    overridden = apply_auto_apply_writes_override(decision, True)
    assert overridden.result == "allow"
    assert overridden.reasons == decision.reasons  # kept for the audit log


def test_approve_is_unchanged_when_auto_apply_writes_is_off() -> None:
    decision = Decision(result="approve")
    assert apply_auto_apply_writes_override(decision, False).result == "approve"


def test_block_is_never_overridden() -> None:
    decision = Decision(result="block")
    assert apply_auto_apply_writes_override(decision, True).result == "block"


def test_allow_is_unchanged() -> None:
    decision = Decision(result="allow")
    assert apply_auto_apply_writes_override(decision, True).result == "allow"


def test_validated_from_approval_keeps_insert_columns() -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from core.connectors.base import ValidatedWriteSQL, WritePreview
    from core.engine.dbcontext import EngineDbContext, WriteProposal, write_approval_action

    validated = ValidatedWriteSQL(
        normalized_sql="INSERT INTO t (name) VALUES (:n)",
        statement_kind="insert",
        table="public.t",
        pk_columns=("id",),
        params={"n": "a"},
        insert_columns=("name",),
    )
    action = write_approval_action(
        cast(
            WriteProposal,
            SimpleNamespace(validated=validated, decision=SimpleNamespace(reasons=[])),
        )
    )
    preview = WritePreview(
        statement_kind="insert",
        table="public.t",
        affected_count=0,
        rows=(),
        truncated=False,
        key_set_hash="h",
    )
    approval = cast(Any, SimpleNamespace(action=action, preview=preview.model_dump(mode="json")))
    got, _ = EngineDbContext.validated_from_approval(approval)
    assert got.insert_columns == ("name",)
    assert got.statement_kind == "insert"


async def test_written_keys_reads_this_steps_undo_entries() -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from core.common.tenancy import tenant_context
    from core.engine.dbcontext import EngineDbContext

    entries = [SimpleNamespace(primary_key={"id": 1}), SimpleNamespace(primary_key={"id": 2})]

    class _Result:
        def scalars(self) -> Any:
            return SimpleNamespace(all=lambda: entries)

    class _Session:
        stmt: Any = None

        async def execute(self, stmt: Any) -> _Result:
            self.stmt = stmt
            return _Result()

    session = _Session()
    ctx = cast(EngineDbContext, SimpleNamespace(session=session, step_id="stp_1"))
    with tenant_context("ten_1"):
        keys = await EngineDbContext.written_keys(ctx)
    assert keys == [{"id": 1}, {"id": 2}]
    sql = str(session.stmt)
    assert "undo_log.step_id" in sql and "ORDER BY undo_log.id" in sql
