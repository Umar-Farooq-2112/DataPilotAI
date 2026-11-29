"""The `for_each` node (R4): iterates a list, running the `each`-branch sub-graph once per item
(exposing `item`/`index` in scope only inside that body) and then the `done`-branch once, with
`results` collecting each iteration's output. See R2/R6 for the graph and scope rules."""

from __future__ import annotations

import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, NotImplementedYet, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import PathStr


class ForEachConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: PathStr
    max_items: int = Field(default=100, ge=1, le=1_000)


class ForEachOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    results: list[Any] = Field(default_factory=list)


FOR_EACH_EXAMPLE: dict[str, Any] = {"items": "find.rows", "max_items": 500}

NODE_SPEC = register_node(
    NodeSpec(
        type="for_each",
        kind="block",
        version=1,
        category="flow",
        display_name="For each",
        description="Runs the per-item chain once per item, then the after-loop chain once.",
        side_effects="none",
        config_model=ForEachConfig,
        output_model=ForEachOutput,
        example=FOR_EACH_EXAMPLE,
    )
)


class ForEachBlock:
    type = "for_each"
    version = 1
    config_schema: builtins.type[BaseModel] = ForEachConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        raise NotImplementedYet("SPEC-007")


_: Block = ForEachBlock()
