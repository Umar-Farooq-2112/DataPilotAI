"""The `ai_step` node (R4): one model call with structured output. This spec must not import
`core/llm_gateway`; the engine (SPEC-007) plugs in `ctx.llm`."""

from __future__ import annotations

import builtins
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

import json
from pathlib import Path

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.jsonschema_lite import structural_schema_error
from core.blocks.registry import register_node
from core.blocks.types import PathStr
from core.common.settings import get_settings
from core.engine.errors import PolicyBlocked, ValidationFailed
from core.workflows import expressions, templates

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
        assert isinstance(config, AiStepConfig)
        try:
            task_text = templates.render(config.task, inputs)
        except (templates.TemplateError, expressions.ExpressionError) as exc:
            raise ValidationFailed(f"task template failed to render: {exc}") from exc

        resolved_inputs: dict[str, Any] = {}
        for name, path_text in config.inputs.items():
            try:
                ast = expressions.parse(path_text)
                resolved_inputs[name] = expressions.evaluate(ast, inputs)
            except expressions.ExpressionError as exc:
                raise ValidationFailed(f"input {name!r} did not resolve: {exc}") from exc

        settings = get_settings()
        data_json = json.dumps(resolved_inputs, default=str, separators=(",", ":"))
        if len(data_json) > settings.ai_step_max_input_chars:
            raise PolicyBlocked(
                f"input is {len(data_json)} characters (max {settings.ai_step_max_input_chars})",
                code="input_too_large",
            )

        prompt_path = Path(__file__).parent / "prompts" / "ai_step.v1.md"
        prompt_template = prompt_path.read_text(encoding="utf-8")
        prompt = prompt_template.replace("{task}", task_text).replace("{data}", data_json)

        result = await ctx.llm.generate(
            config.tier,
            prompt=prompt,
            response_schema=config.output_schema,
            max_output_tokens=config.max_output_tokens,
        )
        output = AiStepOutput(output=result["output"], usage=result.get("usage", {}))
        return StepResult(output=output.model_dump())


_: Block = AiStepBlock()
