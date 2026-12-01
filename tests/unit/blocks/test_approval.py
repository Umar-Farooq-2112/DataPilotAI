"""The `approval` node (SPEC-009 R9), against a fake `ctx.db`/`ctx.suspend`."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from core.blocks.approval import ApprovalBlock, ApprovalConfig
from core.engine.errors import PolicyBlocked, StepSuspended


@dataclass
class FakeApproval:
    id: str = "apr_1"


@dataclass
class FakeDb:
    created: list[dict[str, Any]] = field(default_factory=list)
    auto_created: list[str] = field(default_factory=list)

    async def create_manual_approval(self, *, message: str, timeout_seconds: int) -> FakeApproval:
        self.created.append({"message": message, "timeout_seconds": timeout_seconds})
        return FakeApproval()

    async def create_auto_manual_approval(self, *, message: str) -> FakeApproval:
        self.auto_created.append(message)
        return FakeApproval()


@dataclass
class FakeRunInfo:
    mode: str = "live"


@dataclass
class FakeCtx:
    db: Any
    signal: dict[str, Any] | None = None
    run: FakeRunInfo = field(default_factory=FakeRunInfo)

    async def suspend(self, kind: str, ref: str, *, timeout: int = 0) -> None:  # noqa: ASYNC109
        raise StepSuspended(kind, ref, timeout_seconds=timeout)


async def test_first_run_renders_message_and_suspends() -> None:
    db = FakeDb()
    ctx = FakeCtx(db=db)
    config = ApprovalConfig(message="Follow up on {{ trigger.count }} rows?", timeout="1h")
    with pytest.raises(StepSuspended) as exc_info:
        await ApprovalBlock().run(ctx, config, {"trigger": {"count": 5}})
    assert exc_info.value.kind == "approval"
    assert db.created[0]["message"] == "Follow up on 5 rows?"
    assert db.created[0]["timeout_seconds"] == 3_600


async def test_resume_approved() -> None:
    ctx = FakeCtx(db=FakeDb(), signal={"decision": "approve", "decided_by": "u1", "reason": "ok"})
    config = ApprovalConfig(message="go?")
    result = await ApprovalBlock().run(ctx, config, {})
    assert result.output == {"decision": "approved", "decided_by": "u1", "reason": "ok"}


async def test_resume_rejected_fails_the_step() -> None:
    ctx = FakeCtx(db=FakeDb(), signal={"decision": "reject", "reason": "nope"})
    config = ApprovalConfig(message="go?")
    with pytest.raises(PolicyBlocked) as exc_info:
        await ApprovalBlock().run(ctx, config, {})
    assert exc_info.value.code == "approval_rejected"


async def test_resume_timeout_with_on_timeout_reject() -> None:
    ctx = FakeCtx(db=FakeDb(), signal={"timeout": True})
    config = ApprovalConfig(message="go?", on_timeout="reject")
    with pytest.raises(PolicyBlocked) as exc_info:
        await ApprovalBlock().run(ctx, config, {})
    assert exc_info.value.code == "approval_expired"


async def test_resume_timeout_with_on_timeout_expire_continues() -> None:
    ctx = FakeCtx(db=FakeDb(), signal={"timeout": True})
    config = ApprovalConfig(message="go?", on_timeout="expire")
    result = await ApprovalBlock().run(ctx, config, {})
    assert result.output["decision"] == "expired"


async def test_practice_mode_auto_grants_instead_of_suspending() -> None:
    """SPEC-012 R6: never waits for a human; still records an auto-approved row (R7)."""
    db = FakeDb()
    ctx = FakeCtx(db=db, run=FakeRunInfo(mode="practice"))
    config = ApprovalConfig(message="Follow up on {{ trigger.count }} rows?", timeout="1h")
    result = await ApprovalBlock().run(ctx, config, {"trigger": {"count": 5}})
    assert result.output["decision"] == "approved"
    assert result.output["decided_by"] == "system:practice"
    assert db.auto_created == ["Follow up on 5 rows?"]
