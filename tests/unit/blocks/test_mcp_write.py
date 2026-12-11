"""The `mcp_write` internal node (SPEC-013 R7), against a fake `ctx.db` - mirrors
`tests/unit/blocks/test_db_write.py`'s fixture shape since the write path is the same machinery,
plus asserting the MCP-specific `allowed_tables`/`rules` are threaded through."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from core.blocks.mcp_write import McpWriteBlock, McpWriteConfig, ParamRef
from core.connectors.base import RowDiff, ValidatedWriteSQL, WritePreview
from core.engine.errors import PolicyBlocked, StepSuspended
from core.policy.models import Decision, Reason
from core.policy.rules import MCP_WRITE_RULES


def _validated() -> ValidatedWriteSQL:
    return ValidatedWriteSQL(
        normalized_sql="UPDATE public.orders SET status = :status WHERE order_id = :order_id",
        statement_kind="update",
        table="public.orders",
        pk_columns=("order_id",),
        params={"order_id": 1, "status": "shipped"},
    )


def _preview(key_set_hash: str = "hash-1", affected: int = 1) -> WritePreview:
    return WritePreview(
        statement_kind="update",
        table="public.orders",
        affected_count=affected,
        rows=(RowDiff(pk={"order_id": 1}, before={"status": "a"}, after={"status": "shipped"}),),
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
    seen_allowed_tables: frozenset[str] | None = None
    seen_rules: tuple[Any, ...] | None = None
    seen_allow_delete: bool = False
    seen_params: dict[str, Any] | None = None
    written: list[dict[str, Any]] = field(default_factory=list)
    propose_calls: int = 0

    async def propose_write(
        self,
        sql: str,
        params: dict[str, Any],
        *,
        node_approval_mode: str,
        allowed_tables: frozenset[str] | None = None,
        rules: tuple[Any, ...] | None = None,
        allow_delete: bool = False,
    ) -> Any:
        assert self.proposal is not None
        self.seen_allowed_tables = allowed_tables
        self.seen_rules = rules
        self.seen_allow_delete = allow_delete
        self.seen_params = params
        self.propose_calls += 1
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

    async def reconcile_write(self, side_effect: Any) -> Any:  # pragma: no cover
        raise AssertionError("not used in these unit tests")

    async def reevaluate_write(
        self,
        validated: ValidatedWriteSQL,
        preview: WritePreview,
        *,
        node_approval_mode: str,
        rules: tuple[Any, ...] | None = None,
    ) -> Decision:
        assert self.reevaluate_decision is not None
        return self.reevaluate_decision

    async def written_keys(self) -> list[dict[str, Any]]:
        return self.written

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


def _config(**kwargs: Any) -> McpWriteConfig:
    base: dict[str, Any] = {
        "sql": "UPDATE public.orders SET status = :status WHERE order_id = :order_id",
        "params": {"order_id": 1, "status": "shipped"},
        "allowed_tables": ["public.orders"],
    }
    base.update(kwargs)
    return McpWriteConfig.model_validate(base)


async def test_allowed_write_applies_immediately_and_scopes_the_proposal() -> None:
    db = FakeWriteDb(
        proposal=_Proposal(
            decision=Decision(result="allow"), validated=_validated(), preview=_preview()
        ),
        apply_result={"affected_rows": 1, "key_set_hash": "hash-1", "undo_step_id": "stp_1"},
    )
    ctx = FakeCtx(db=db)
    result = await McpWriteBlock().run(ctx, _config(approval="auto_if_rows_under:5"), {})
    assert result.output["affected_rows"] == 1
    assert db.seen_allowed_tables == frozenset({"public.orders"})
    assert db.seen_rules is MCP_WRITE_RULES
    assert db.seen_allow_delete is True


async def test_blocked_write_raises_policy_blocked_with_reasons() -> None:
    decision = Decision(
        result="block",
        reasons=(Reason(rule="McpWritePolicy", code="mcp_row_limit", message="over cap"),),
    )
    db = FakeWriteDb(
        proposal=_Proposal(decision=decision, validated=_validated(), preview=_preview())
    )
    ctx = FakeCtx(db=db)
    with pytest.raises(PolicyBlocked) as exc_info:
        await McpWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "policy_blocked"
    assert "over cap" in str(exc_info.value)


async def test_approval_required_suspends(base_env: None) -> None:
    decision = Decision(
        result="approve", reasons=(Reason(rule="NodeApprovalPolicy", code="x", message="y"),)
    )
    db = FakeWriteDb(
        proposal=_Proposal(decision=decision, validated=_validated(), preview=_preview())
    )
    ctx = FakeCtx(db=db)
    with pytest.raises(StepSuspended) as exc_info:
        await McpWriteBlock().run(ctx, _config(approval="always"), {})
    assert exc_info.value.kind == "approval"
    assert len(db.created_approvals) == 1


async def test_resume_after_reject_fails_the_step() -> None:
    db = FakeWriteDb()
    ctx = FakeCtx(db=db, signal={"decision": "reject", "reason": "no"})
    with pytest.raises(PolicyBlocked) as exc_info:
        await McpWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "approval_rejected"


async def test_resume_after_timeout_fails_the_step() -> None:
    db = FakeWriteDb()
    ctx = FakeCtx(db=db, signal={"timeout": True})
    with pytest.raises(PolicyBlocked) as exc_info:
        await McpWriteBlock().run(ctx, _config(), {})
    assert exc_info.value.code == "approval_expired"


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
            "params": {"order_id": 1, "status": "shipped"},
            "select_before_sql": None,
        },
        preview=_preview().model_dump(mode="json"),
    )
    db.created_approvals.append(approval)
    ctx = FakeCtx(db=db, signal={"decision": "approve", "approval_id": "apr_1"})
    result = await McpWriteBlock().run(ctx, _config(), {})
    assert result.output["affected_rows"] == 2


def _allow_db(**kw: Any) -> FakeWriteDb:
    return FakeWriteDb(
        proposal=_Proposal(
            decision=Decision(result="allow"), validated=_validated(), preview=_preview()
        ),
        apply_result={"affected_rows": 1, "undo_step_id": "s"},
        **kw,
    )


def _ref_config() -> McpWriteConfig:
    return _config(
        param_refs={"order_id": ParamRef(node="write_1", column="id")}, params={"qty": 2}
    )


async def test_ref_is_resolved_from_the_earlier_nodes_single_written_row() -> None:
    db = _allow_db(written=[{"id": 9}])
    await McpWriteBlock().run(
        FakeCtx(db=db), _ref_config(), {"write_1": {"written_keys": [{"id": 41}]}}
    )
    assert db.seen_params == {"qty": 2, "order_id": 41}


@pytest.mark.parametrize(
    "inputs",
    [
        {"write_1": {"written_keys": [{"id": 1}, {"id": 2}]}},
        {"write_1": {"written_keys": []}},
        {"write_1": {"written_keys": [{"other": 1}]}},
        {},
    ],
)
async def test_ambiguous_ref_fails_closed(inputs: dict[str, Any]) -> None:
    db = _allow_db()
    with pytest.raises(PolicyBlocked) as e:
        await McpWriteBlock().run(FakeCtx(db=db), _ref_config(), inputs)
    assert e.value.code == "ambiguous_step_reference"
    assert db.propose_calls == 0


async def test_output_includes_written_keys_and_reconciled_row_count() -> None:
    db = FakeWriteDb(
        proposal=_Proposal(
            decision=Decision(result="allow"), validated=_validated(), preview=_preview()
        ),
        apply_result={"affected_rows": None, "undo_step_id": "s"},
        written=[{"id": 7}],
    )
    out = (await McpWriteBlock().run(FakeCtx(db=db), _config(), {})).output
    assert out["written_keys"] == [{"id": 7}]
    assert out["affected_rows"] == 1


async def test_auto_policy_and_large_n_are_accepted() -> None:
    _config(approval="auto")
    _config(approval="auto_if_rows_under:500")
    with pytest.raises(ValueError):
        _config(approval="auto_if_rows_under:0")
