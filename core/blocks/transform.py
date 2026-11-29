"""The `transform` node (R4): declarative, side-effect-free data reshaping. Each operation is a
discriminated union member on `op`; `filter`/`map` expressions use the expression language
(`core/workflows/expressions.py`)."""

from __future__ import annotations

import builtins
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, NotImplementedYet, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import PathStr


class SelectOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["select"]
    fields: list[str] = Field(min_length=1)


class RenameOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["rename"]
    map: dict[str, str] = Field(min_length=1)


class FilterOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["filter"]
    expr: str = Field(min_length=1, max_length=500)


class MapOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["map"]
    fields: dict[str, str] = Field(min_length=1)


class CountOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["count"]


class SumOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["sum"]
    field: str = Field(min_length=1)


class GroupByOp(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: Literal["group_by"]
    keys: list[str] = Field(min_length=1)
    aggregates: dict[str, str] = Field(default_factory=dict)


Operation = Annotated[
    SelectOp | RenameOp | FilterOp | MapOp | CountOp | SumOp | GroupByOp,
    Field(discriminator="op"),
]


class TransformConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: PathStr
    operations: list[Operation] = Field(min_length=1, max_length=20)


class TransformOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    result: Any = None


TRANSFORM_EXAMPLE: dict[str, Any] = {
    "source": "find.rows",
    "operations": [{"op": "select", "fields": ["order_id", "customer_id"]}],
}

NODE_SPEC = register_node(
    NodeSpec(
        type="transform",
        kind="block",
        version=1,
        category="data",
        display_name="Transform",
        description="Reshapes a list of rows with declarative operations (no side effects).",
        side_effects="none",
        config_model=TransformConfig,
        output_model=TransformOutput,
        example=TRANSFORM_EXAMPLE,
    )
)


class TransformBlock:
    type = "transform"
    version = 1
    config_schema: builtins.type[BaseModel] = TransformConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        raise NotImplementedYet("SPEC-007")


_: Block = TransformBlock()
