"""The `db_read` node (R4): runs a single `SELECT`. SQL is checked by an injectable `SqlChecker`
(default: parses with `sqlglot` and verifies it is a single `SELECT`); SPEC-007/SPEC-011 plug in
the DB gateway's validator with `allowed_tables`. This module must not import `core/db_gateway`."""

from __future__ import annotations

import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import is_path_ref
from core.workflows import expressions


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
        assert isinstance(config, DbReadConfig)
        resolved_params = _resolve_params(config.params, inputs)
        # `ctx.db` (core/engine/dbcontext.py) already translates every gateway/connector
        # exception into a `core.engine.errors` exception; this module must not import
        # `core.db_gateway`/`core.connectors` itself (R14, the import-linter contract that keeps
        # workflow nodes from talking to a database directly).
        result = await ctx.db.run_select(
            config.sql, resolved_params, max_rows=config.max_rows, timeout_s=config.timeout_s
        )

        column_names = [c.name for c in result.columns]
        rows = [dict(zip(column_names, row, strict=True)) for row in result.rows]
        output = DbReadOutput(rows=rows, row_count=result.row_count, truncated=result.truncated)
        return StepResult(output=output.model_dump())


def _resolve_params(params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for key, value in params.items():
        path_text = is_path_ref(value)
        if path_text is None:
            resolved[key] = value
            continue
        ast = expressions.parse(path_text)
        resolved[key] = expressions.evaluate(ast, inputs)
    return resolved


_: Block = DbReadBlock()
