"""The `db_write` node (SPEC-009 R9), against a fake `ctx.db`/`ctx.side_effect`/`ctx.suspend` (no
database, no engine): allow/approve/block, resume after approve/reject/timeout, and the apply-time
conflict retry (R6.2)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from core.blocks.db_write import DbWriteBlock, DbWriteConfig
from core.connectors.base import RowDiff, ValidatedWriteSQL, WritePreview
from core.engine.errors import PolicyBlocked, StepSuspended
from core.policy.models import Decision, Reason


def _validated(
    sql: str = "UPDATE orders SET status = 'x' WHERE order_id = :id",
) -> ValidatedWriteSQL:
    return ValidatedWriteSQL(
        normalized_sql=sql,
        statement_kind="update",
        table="public.orders",
        pk_columns=("order_id",),
        params={"id": 1},
    )


def _preview(key_set_hash: str = "hash-1", affected: int = 1) -> WritePreview:
    return WritePreview(
        statement_kind="update",
        table="public.orders",
        affected_count=affected,
        rows=(RowDiff(pk={"order_id": 1}, before={"status": "a"}, after={"status": "x"}),),
        truncated=False,
        key_set_hash=key_set_hash,
    )


@dataclass
class _Proposal:
    decision: Decision
    validated: ValidatedWriteSQL
    preview: WritePreview


@dataclass
class FakeApproval:
    id: str
    action: dict[str, Any] = field(default_factory=dict)
    preview: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeWriteDb:
    proposal: _Proposal | None = None
    apply_result: Any = None
    apply_results: list[Any] = field(default_factory=list)
    reevaluate_decision: Decision | None = None
    created_approvals: list[FakeApproval] = field(default_factory=list)
    superseded: list[str] = field(default_factory=list)

    async def propose_write(
        self, sql: str, params: dict[str, Any], *, node_approval_mode: str
    ) -> Any:
        assert self.proposal is not None
        return self.proposal

    async def create_write_approval(self, *, proposal: Any, timeout_seconds: int) -> FakeApproval:
        approval = FakeApproval(
            id=f"apr_{len(self.created_approvals) + 1}",
            action={
                "kind": "db_write",
                "sql": proposal.validated.normalized_sql,
                "statement_kind": proposal.validated.statement_kind,
                "table": proposal.validated.table,
                "pk_columns": list(proposal.validated.pk_columns),
                "params": proposal.validated.params,
                "select_before_sql": proposal.validated.select_before_sql,
            },
            preview=proposal.preview.model_dump(mode="json"),
        )
        self.created_approvals.append(approval)
        return approval

    async def get_approval(self, approval_id: str) -> FakeApproval:
        return next(a for a in self.created_approvals if a.id == approval_id)

    def validated_from_approval(
        self, approval: FakeApproval
    ) -> tuple[ValidatedWriteSQL, WritePreview]:
        action = approval.action
        validated = ValidatedWriteSQL(
            normalized_sql=action["sql"],
            statement_kind=action["statement_kind"],
            table=action["table"],
            pk_columns=tuple(action["pk_columns"]),
            params=action["params"],
            select_before_sql=action.get("select_before_sql"),
        )
        return validated, WritePreview.model_validate(approval.preview)

    async def apply_write(self, validated: ValidatedWriteSQL, preview: WritePreview) -> Any:
        if self.apply_results:
            return self.apply_results.pop(0)
        return self.apply_result

    async def reconcile_write(self, side_effect: Any) -> Any:  # pragma: no cover - not exercised
        raise AssertionError("not used in these unit tests")

    async def reevaluate_write(
        self, validated: ValidatedWriteSQL, preview: WritePreview, *, node_approval_mode: str
    ) -> Decision:
        assert self.reevaluate_decision is not None
        return self.reevaluate_decision

    async def mark_approval_superseded(self, approval_id: str) -> None:
        self.superseded.append(approval_id)

    async def create_auto_write_approval(self, *, proposal: Any) -> FakeApproval:
        return await self.create_write_approval(proposal=proposal, timeout_seconds=0)


@dataclass
class FakeRunInfo:
    mode: str = "live"
    run_id: str = "run_1"


@dataclass
class FakeCtx:
    db: Any
    signal: dict[str, Any] | None = None
    suspended: tuple[str, str, int] | None = None
    run: FakeRunInfo = field(default_factory=FakeRunInfo)

    async def side_effect(
        self, kind: str, fingerprint: str, fn: Any, *, reconcile: Any = None
    ) -> Any:
        return await fn()

    async def suspend(self, kind: str, ref: str, *, timeout: int = 0) -> None:  # noqa: ASYNC109
        self.suspended = (kind, ref, timeout)
        raise StepSuspended(kind, ref, timeout_seconds=timeout)


def _config(**kwargs: Any) -> DbWriteConfig:
    base = {"sql": "UPDATE orders SET status = 'x' WHERE order_id = :id", "params": {"id": 1}}
    base.update(kwargs)
    return DbWriteConfig.model_validate(base)


async def test_allowed_write_applies_immediately() -> None:
    db = FakeWriteDb(
        proposal=_Proposal(
            decision=Decision(result="allow"), validated=_validated(), preview=_preview()
        ),
        apply_result={"affected_rows": 1, "key_set_hash": "hash-1", "undo_step_id": "stp_1"},
    )
    ctx = FakeCtx(db=db)
    result = await DbWriteBlock().run(ctx, _config(approval="auto"), {})
    assert result.output["affected_rows"] == 1
    assert result.output["undo_ref"] == "stp_1"


async def test_blocked_write_raises_policy_blocked_with_reasons() -> None:
    decision = Decision(
        result="block",
        reasons=(Reason(rule="RowLimit", code="row_limit_block", message="too many rows"),),
    )
    db = FakeWriteDb(
        proposal=_Proposal(decision=decision, validated=_validated(), preview=_preview())
    )
    ctx = FakeCtx(db=db)
    with pytest.raises(PolicyBlocked) as exc_info:
        await DbWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "policy_blocked"
    assert "too many rows" in str(exc_info.value)


async def test_approval_required_suspends(base_env: None) -> None:
    decision = Decision(
        result="approve", reasons=(Reason(rule="NodeApprovalPolicy", code="x", message="y"),)
    )
    db = FakeWriteDb(
        proposal=_Proposal(decision=decision, validated=_validated(), preview=_preview())
    )
    ctx = FakeCtx(db=db)
    with pytest.raises(StepSuspended) as exc_info:
        await DbWriteBlock().run(ctx, _config(approval="always"), {})
    assert exc_info.value.kind == "approval"
    assert len(db.created_approvals) == 1


async def test_resume_after_approve_applies_the_write() -> None:
    db = FakeWriteDb(
        apply_result={"affected_rows": 2, "key_set_hash": "h", "undo_step_id": "stp_2"}
    )
    approval = FakeApproval(
        id="apr_1",
        action={
            "kind": "db_write",
            "sql": _validated().normalized_sql,
            "statement_kind": "update",
            "table": "public.orders",
            "pk_columns": ["order_id"],
            "params": {"id": 1},
            "select_before_sql": None,
        },
        preview=_preview().model_dump(mode="json"),
    )
    db.created_approvals.append(approval)
    ctx = FakeCtx(db=db, signal={"decision": "approve", "approval_id": "apr_1", "decided_by": "u1"})
    result = await DbWriteBlock().run(ctx, _config(), {})
    assert result.output["affected_rows"] == 2


async def test_resume_after_reject_fails_the_step() -> None:
    db = FakeWriteDb()
    ctx = FakeCtx(db=db, signal={"decision": "reject", "reason": "no"})
    with pytest.raises(PolicyBlocked) as exc_info:
        await DbWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "approval_rejected"


async def test_resume_after_timeout_fails_the_step() -> None:
    db = FakeWriteDb()
    ctx = FakeCtx(db=db, signal={"timeout": True})
    with pytest.raises(PolicyBlocked) as exc_info:
        await DbWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "approval_expired"


async def test_apply_conflict_then_allow_retries_with_fresh_preview() -> None:
    stale_preview = _preview(key_set_hash="stale")
    fresh_preview = _preview(key_set_hash="fresh")
    db = FakeWriteDb(
        proposal=_Proposal(
            decision=Decision(result="allow"), validated=_validated(), preview=stale_preview
        ),
        apply_results=[
            {"conflict": True, "preview": fresh_preview.model_dump(mode="json")},
            {"affected_rows": 1, "key_set_hash": "fresh", "undo_step_id": "stp_3"},
        ],
        reevaluate_decision=Decision(result="allow"),
    )
    ctx = FakeCtx(db=db)
    result = await DbWriteBlock().run(ctx, _config(approval="auto"), {})
    assert result.output["affected_rows"] == 1


async def test_apply_conflict_then_approve_supersedes_old_approval_and_suspends(
    base_env: None,
) -> None:
    stale_preview = _preview(key_set_hash="stale")
    fresh_preview = _preview(key_set_hash="fresh")
    db = FakeWriteDb(
        apply_results=[{"conflict": True, "preview": fresh_preview.model_dump(mode="json")}],
        reevaluate_decision=Decision(result="approve"),
    )
    approval = FakeApproval(
        id="apr_old",
        action={
            "kind": "db_write",
            "sql": _validated().normalized_sql,
            "statement_kind": "update",
            "table": "public.orders",
            "pk_columns": ["order_id"],
            "params": {"id": 1},
            "select_before_sql": None,
        },
        preview=stale_preview.model_dump(mode="json"),
    )
    db.created_approvals.append(approval)
    ctx = FakeCtx(db=db, signal={"decision": "approve", "approval_id": "apr_old"})
    with pytest.raises(StepSuspended):
        await DbWriteBlock().run(ctx, _config(), {})
    assert db.superseded == ["apr_old"]
    assert len(db.created_approvals) == 2  # the old one, plus the new one just created


async def test_practice_mode_auto_grants_instead_of_suspending(base_env: None) -> None:
    """SPEC-012 R6: a practice run never waits for a human; the write applies immediately and
    an auto-approved `approvals` row is still recorded (for the report, R7)."""
    decision = Decision(
        result="approve", reasons=(Reason(rule="NodeApprovalPolicy", code="x", message="y"),)
    )
    db = FakeWriteDb(
        proposal=_Proposal(decision=decision, validated=_validated(), preview=_preview()),
        apply_result={"affected_rows": 1, "key_set_hash": "hash-1", "undo_step_id": "stp_1"},
    )
    ctx = FakeCtx(db=db, run=FakeRunInfo(mode="practice"))
    result = await DbWriteBlock().run(ctx, _config(approval="always"), {})
    assert result.output["affected_rows"] == 1
    assert len(db.created_approvals) == 1
    assert ctx.suspended is None
