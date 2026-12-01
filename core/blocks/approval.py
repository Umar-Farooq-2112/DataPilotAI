"""The `approval` node (R4): waits for a person to approve, reject, or until `timeout` expires.
SPEC-009 R5/R9 implements the wait: `ctx.db.create_manual_approval` writes the `approvals` row
(no SQL, no preview, just a message) and `ctx.suspend` parks the step; on resume, `ctx.signal`
carries the decision (set by `POST /v1/approvals/{id}/decide` via `core.engine.service.signal`,
or `{"timeout": True}` from the engine's generic suspend-timeout check)."""

from __future__ import annotations

import builtins
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.engine.errors import PolicyBlocked
from core.workflows import expressions, templates

TIMEOUT_PATTERN = r"^\d+[smhd]$"
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3_600, "d": 86_400}
_MIN_SECONDS = 60
_MAX_SECONDS = 30 * 86_400


class ApprovalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=1_000)
    timeout: str = Field(default="7d", pattern=TIMEOUT_PATTERN)
    on_timeout: Literal["reject", "expire"] = "reject"

    @field_validator("timeout")
    @classmethod
    def _check_timeout_range(cls, value: str) -> str:
        match = re.match(TIMEOUT_PATTERN, value)
        assert match is not None  # guaranteed by the field pattern
        amount = int(value[:-1])
        unit = value[-1]
        seconds = amount * _UNIT_SECONDS[unit]
        if not (_MIN_SECONDS <= seconds <= _MAX_SECONDS):
            raise ValueError("timeout must be between 1 minute and 30 days")
        return value


def timeout_seconds(timeout: str) -> int:
    amount = int(timeout[:-1])
    unit = timeout[-1]
    return amount * _UNIT_SECONDS[unit]


class ApprovalOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected", "expired"]
    decided_by: str | None = None
    reason: str | None = None


APPROVAL_EXAMPLE: dict[str, Any] = {
    "message": "Follow up on {{ find.row_count }} stuck orders?",
    "timeout": "7d",
    "on_timeout": "reject",
}

NODE_SPEC = register_node(
    NodeSpec(
        type="approval",
        kind="block",
        version=1,
        category="human",
        display_name="Approval",
        description="Waits for a person to approve or reject, or until the timeout expires.",
        side_effects="waits_for_human",
        config_model=ApprovalConfig,
        output_model=ApprovalOutput,
        example=APPROVAL_EXAMPLE,
    )
)


class ApprovalBlock:
    type = "approval"
    version = 1
    config_schema: builtins.type[BaseModel] = ApprovalConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, ApprovalConfig)

        if ctx.signal is None:
            try:
                message = templates.render(config.message, inputs)
            except (templates.TemplateError, expressions.ExpressionError) as exc:
                raise PolicyBlocked(
                    f"message template failed to render: {exc}", code="validation_failed"
                ) from exc
            if ctx.run.mode == "practice":
                # SPEC-012 R6: auto-granted, never suspended; the report shows it would have
                # required a human (R7).
                await ctx.db.create_auto_manual_approval(message=message)
                output = ApprovalOutput(decision="approved", decided_by="system:practice")
                return StepResult(output=output.model_dump())
            approval = await ctx.db.create_manual_approval(
                message=message, timeout_seconds=timeout_seconds(config.timeout)
            )
            await ctx.suspend("approval", approval.id, timeout=timeout_seconds(config.timeout))
            raise AssertionError("unreachable: ctx.suspend always raises")

        signal = ctx.signal
        if signal.get("timeout"):
            if config.on_timeout == "expire":
                output = ApprovalOutput(decision="expired")
                return StepResult(output=output.model_dump())
            raise PolicyBlocked("approval expired", code="approval_expired")

        decision = signal.get("decision")
        if decision == "reject":
            raise PolicyBlocked(
                str(signal.get("reason") or "approval rejected"), code="approval_rejected"
            )
        if decision == "approve":
            output = ApprovalOutput(
                decision="approved",
                decided_by=signal.get("decided_by"),
                reason=signal.get("reason"),
            )
            return StepResult(output=output.model_dump())
        raise PolicyBlocked(f"unexpected signal: {signal!r}", code="internal_error")


_: Block = ApprovalBlock()
