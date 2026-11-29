"""The `db_read` node (R4): runs a single `SELECT`. SQL is checked by an injectable `SqlChecker`
(default: parses with `sqlglot` and verifies it is a single `SELECT`); SPEC-007/SPEC-011 plug in
the DB gateway's validator with `allowed_tables`. This module must not import `core/db_gateway`."""

from __future__ import annotations

import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, NotImplementedYet, StepContext, StepResult
from core.blocks.registry import register_node


class DbReadConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str = Field(min_length=1, max_length=20_000)
    params: dict[str, Any] = Field(default_factory=dict)
    max_rows: int = Field(default=500, ge=1, le=10_000)
    timeout_s: int = Field(default=30, ge=1, le=120)


class DbReadOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rows: list[dict[str, Any]]
    row_count: int
    truncated: bool


DB_READ_EXAMPLE: dict[str, Any] = {
    "sql": "SELECT order_id, customer_id FROM orders WHERE status = 'pending'"
    " AND created_at < now() - interval '7 days'",
    "max_rows": 500,
}

NODE_SPEC = register_node(
    NodeSpec(
        type="db_read",
        kind="block",
        version=1,
        category="data",
        display_name="Read from database",
        description="Runs a single SELECT against the connected database.",
        side_effects="reads_database",
        config_model=DbReadConfig,
        output_model=DbReadOutput,
        example=DB_READ_EXAMPLE,
    )
)


class DbReadBlock:
    type = "db_read"
    version = 1
    config_schema: builtins.type[BaseModel] = DbReadConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        raise NotImplementedYet("SPEC-007")


_: Block = DbReadBlock()
