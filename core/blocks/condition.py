"""The `condition` node (R4): evaluates `expr` (R5) and branches `true`/`false`."""

from __future__ import annotations

import builtins
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.engine.errors import NonRetryableError
from core.workflows import expressions


class ConditionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expr: str = Field(min_length=1, max_length=500)


class ConditionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch: Literal["true", "false"]


CONDITION_EXAMPLE: dict[str, Any] = {"expr": "find.row_count > 0"}

NODE_SPEC = register_node(
    NodeSpec(
        type="condition",
        kind="block",
        version=1,
        category="flow",
        description="Evaluates a boolean expression and branches true/false.",
        display_name="Condition",
        side_effects="none",
        config_model=ConditionConfig,
        output_model=ConditionOutput,
        example=CONDITION_EXAMPLE,
    )
)


class ConditionBlock:
    type = "condition"
    version = 1
    config_schema: builtins.type[BaseModel] = ConditionConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, ConditionConfig)
        try:
            ast = expressions.parse(config.expr)
            value = expressions.evaluate(ast, inputs)
        except expressions.ExpressionError as exc:
            raise NonRetryableError(
                f"condition expression failed: {exc}", code="bad_expression"
            ) from exc
        branch: Literal["true", "false"] = "true" if bool(value) else "false"
        return StepResult(output=ConditionOutput(branch=branch).model_dump(), branch=branch)


_: Block = ConditionBlock()
