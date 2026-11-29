"""The `ai_step` node (R4): one model call with structured output. This spec must not import
`core/llm_gateway`; the engine (SPEC-007) plugs in `ctx.llm`."""

from __future__ import annotations

import builtins
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from core.blocks.base import Block, NodeSpec, NotImplementedYet, StepContext, StepResult
from core.blocks.jsonschema_lite import structural_schema_error
from core.blocks.registry import register_node
from core.blocks.types import PathStr

DEFAULT_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"text": {"type": "string"}},
    "required": ["text"],
}


class AiStepConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=1, max_length=4_000)
    tier: Literal["small", "mid", "top"] = "small"
    inputs: dict[str, PathStr] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=lambda: dict(DEFAULT_OUTPUT_SCHEMA))
    max_output_tokens: int = Field(default=512, ge=1, le=4_096)

    @field_validator("output_schema")
    @classmethod
    def _valid_output_schema(cls, value: dict[str, Any]) -> dict[str, Any]:
        error = structural_schema_error(value)
        if error is not None:
            raise ValueError(f"not a valid JSON Schema: {error}")
        return value


class AiStepOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    output: dict[str, Any]
    usage: dict[str, Any] = Field(default_factory=dict)


AI_STEP_EXAMPLE: dict[str, Any] = {
    "task": "Write a short, polite follow-up message for this order",
    "tier": "small",
    "inputs": {"order": "each.item"},
    "output_schema": {
        "type": "object",
        "properties": {"message": {"type": "string"}},
        "required": ["message"],
    },
}

NODE_SPEC = register_node(
    NodeSpec(
        type="ai_step",
        kind="block",
        version=1,
        category="ai",
        display_name="AI step",
        description="Calls a model and validates its output against a JSON Schema.",
        side_effects="calls_model",
        config_model=AiStepConfig,
        output_model=AiStepOutput,
        example=AI_STEP_EXAMPLE,
    )
)


class AiStepBlock:
    type = "ai_step"
    version = 1
    config_schema: builtins.type[BaseModel] = AiStepConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        raise NotImplementedYet("SPEC-007")


_: Block = AiStepBlock()
