"""The `approval` node (R4): waits for a person to approve, reject, or until `timeout` expires.
The policy/approvals engine (SPEC-009) implements the wait; this spec only defines the shape."""

from __future__ import annotations

import builtins
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.engine.errors import NodeNotImplemented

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
        raise NodeNotImplemented("approval", "SPEC-009")


_: Block = ApprovalBlock()
