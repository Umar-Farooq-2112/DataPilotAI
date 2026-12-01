"""`_practice_prepare` (R6): the internal node the engine splices in ahead of a practiced
workflow's own start node. Creates the scratch copy and records stats; every later step of the
same run is redirected to it by `core/engine/runner.py` (not by this node — nodes never talk to
the database directly, only through `ctx.db`).

Registered unconditionally (not test-gated): unlike `core/blocks/testing.py`'s `_test_*` nodes,
this one runs in every practice run, in every environment. `internal=True` still keeps it out of
`GET /v1/nodes` and ordinary user workflows."""

from __future__ import annotations

import builtins
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node


class PracticePrepareConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql_statements: list[str] = Field(default_factory=list)
    max_tables: int = Field(ge=1)
    max_rows_per_table: int = Field(ge=1)
    max_rows_total: int = Field(ge=1)
    large_table_policy: Literal["fail", "recent"] = "fail"
    limit_items: int | None = Field(default=None, ge=1)
    llm_mode: Literal["real", "fake"] = "real"


class PracticePrepareOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    database_name: str
    tables: list[str]
    table_stats: list[dict[str, Any]]
    warnings: list[dict[str, Any]]
    total_rows: int


PRACTICE_PREPARE_EXAMPLE: dict[str, Any] = {
    "sql_statements": ["SELECT * FROM orders"],
    "max_tables": 40,
    "max_rows_per_table": 50_000,
    "max_rows_total": 500_000,
    "large_table_policy": "fail",
}

NODE_SPEC = register_node(
    NodeSpec(
        type="_practice_prepare",
        kind="block",
        version=1,
        category="flow",
        display_name="Practice: prepare copy",
        description="Internal: creates the practice scratch database copy.",
        side_effects="writes_database",
        config_model=PracticePrepareConfig,
        output_model=PracticePrepareOutput,
        example=PRACTICE_PREPARE_EXAMPLE,
        internal=True,
    )
)


class PracticePrepareBlock:
    type = "_practice_prepare"
    version = 1
    config_schema: builtins.type[BaseModel] = PracticePrepareConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, PracticePrepareConfig)
        result = await ctx.db.create_practice_copy(
            sql_statements=config.sql_statements,
            max_tables=config.max_tables,
            max_rows_per_table=config.max_rows_per_table,
            max_rows_total=config.max_rows_total,
            large_table_policy=config.large_table_policy,
        )
        output = PracticePrepareOutput(
            database_name=result["database_name"],
            tables=result["tables"],
            table_stats=result["table_stats"],
            warnings=result["warnings"],
            total_rows=result["total_rows"],
        )
        return StepResult(output=output.model_dump())


_: Block = PracticePrepareBlock()
