"""The `db_write` node (R4): runs a single `UPDATE` or `INSERT` (never `DELETE` or DDL). SQL is
checked the same way as `db_read` (see that module's docstring). The policy engine (SPEC-009) has
the final say over `approval`; this spec only validates its syntax."""

from __future__ import annotations

import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.engine.errors import NodeNotImplemented
from core.blocks.registry import register_node

APPROVAL_PATTERN = r"^(auto|always|auto_if_rows_under:\d+)$"


class DbWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    expected_max_rows: int | None = Field(default=None, ge=1, le=10_000)
    approval: str = Field(default="always", pattern=APPROVAL_PATTERN)

    @field_validator("approval")
    @classmethod
    def _check_rows_under_range(cls, value: str) -> str:
        if value.startswith("auto_if_rows_under:"):
            n = int(value.split(":", 1)[1])
            if not (1 <= n <= 10_000):
                raise ValueError("auto_if_rows_under:N requires N between 1 and 10,000")
        return value


class DbWriteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    affected_rows: int
    undo_ref: str | None = None


DB_WRITE_EXAMPLE: dict[str, Any] = {
    "sql": "UPDATE orders SET status = 'followed_up' WHERE order_id = :order_id",
    "params": {"order_id": {"path": "each.item.order_id"}},
    "approval": "auto_if_rows_under:100",
}

NODE_SPEC = register_node(
    NodeSpec(
        type="db_write",
        kind="block",
        version=1,
        category="data",
        display_name="Write to database",
        description="Runs a single UPDATE or INSERT against the connected database.",
        side_effects="writes_database",
        config_model=DbWriteConfig,
        output_model=DbWriteOutput,
        example=DB_WRITE_EXAMPLE,
    )
)


class DbWriteBlock:
    type = "db_write"
    version = 1
    config_schema: builtins.type[BaseModel] = DbWriteConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        raise NodeNotImplemented("db_write", "SPEC-009")


_: Block = DbWriteBlock()
