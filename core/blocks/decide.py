"""The `decide` node (R4): asks one or more structured questions about an input and gets back a
choice, a score or a boolean per question, each with a probability. This spec must not import
`core/llm_gateway`."""

from __future__ import annotations

import builtins
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import PathStr
from core.engine.errors import ValidationFailed
from core.workflows import expressions


class DecideQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    prompt: str = Field(min_length=1)
    kind: Literal["choice", "score", "boolean"]
    choices: list[str] | None = None

    @model_validator(mode="after")
    def _check_choices(self) -> DecideQuestion:
        if self.kind == "choice":
            if self.choices is None or not (2 <= len(self.choices) <= 10):
                raise ValueError("a 'choice' question needs 2-10 choices")
            if len(set(self.choices)) != len(self.choices):
                raise ValueError("'choice' choices must be unique")
        elif self.choices is not None:
            raise ValueError("'choices' is only valid for a 'choice' question")
        return self


class DecideConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: PathStr
    questions: list[DecideQuestion] = Field(min_length=1, max_length=10)


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    choice: str | None = None
    score: float | None = None
    probability: float


class DecideOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decisions: dict[str, Decision]


DECIDE_EXAMPLE: dict[str, Any] = {
    "input": "each.item",
    "questions": [
        {"id": "risky", "prompt": "Is this order risky?", "kind": "boolean"},
    ],
}

NODE_SPEC = register_node(
    NodeSpec(
        type="decide",
        kind="block",
        version=1,
        category="ai",
        display_name="Decide",
        description="Asks structured questions about an input and gets back scored decisions.",
        side_effects="calls_model",
        config_model=DecideConfig,
        output_model=DecideOutput,
        example=DECIDE_EXAMPLE,
    )
)


class DecideBlock:
    type = "decide"
    version = 1
    config_schema: builtins.type[BaseModel] = DecideConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        assert isinstance(config, DecideConfig)
        try:
            ast = expressions.parse(config.input)
            resolved_input = expressions.evaluate(ast, inputs)
        except expressions.ExpressionError as exc:
            raise ValidationFailed(f"'input' did not resolve: {exc}") from exc
        if not isinstance(resolved_input, (str, dict)):
            resolved_input = {"value": resolved_input}

        result = await ctx.llm.decide(
            input=resolved_input,
            questions=[q.model_dump() for q in config.questions],
        )
        decisions_raw: dict[str, Any] = result.get("decisions", {})
        decisions = {
            question.id: Decision(
                choice=decisions_raw.get(question.id, {}).get("choice"),
                score=decisions_raw.get(question.id, {}).get("score"),
                probability=decisions_raw.get(question.id, {}).get("probability", 1.0),
            )
            for question in config.questions
        }
        output = DecideOutput(decisions=decisions)
        return StepResult(output=output.model_dump())


_: Block = DecideBlock()
