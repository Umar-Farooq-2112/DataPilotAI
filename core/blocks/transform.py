"""The `transform` node (R4): declarative, side-effect-free data reshaping. Each operation is a
discriminated union member on `op`; `filter`/`map` expressions use the expression language
(`core/workflows/expressions.py`)."""

from __future__ import annotations

import builtins
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.blocks.types import PathStr
from core.engine.errors import PolicyBlocked, ValidationFailed
from core.workflows import expressions

MAX_TRANSFORM_INPUT_ITEMS = 100_000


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
        assert isinstance(config, TransformConfig)
        try:
            ast = expressions.parse(config.source)
            value = expressions.evaluate(ast, inputs)
        except expressions.ExpressionError as exc:
            raise ValidationFailed(f"'source' did not resolve: {exc}") from exc
        if not isinstance(value, list):
            raise ValidationFailed(f"'source' must resolve to a list, got {type(value).__name__}")
        if len(value) > MAX_TRANSFORM_INPUT_ITEMS:
            raise PolicyBlocked(
                f"input list has {len(value)} items (max {MAX_TRANSFORM_INPUT_ITEMS})",
                code="limit_exceeded",
            )

        result: Any = list(value)
        for op in config.operations:
            result = _apply_operation(op, result)
        return StepResult(output=TransformOutput(result=result).model_dump())


def _row_context(row: Any) -> dict[str, Any]:
    return {"item": row}


def _apply_operation(op: Operation, result: Any) -> Any:
    if not isinstance(result, list):
        raise ValidationFailed(
            f"operation {op.op!r} requires a list input, got {type(result).__name__}"
        )
    if isinstance(op, SelectOp):
        return [
            {field: row.get(field) for field in op.fields} if isinstance(row, dict) else row
            for row in result
        ]
    if isinstance(op, RenameOp):
        return [
            {op.map.get(key, key): value for key, value in row.items()}
            if isinstance(row, dict)
            else row
            for row in result
        ]
    if isinstance(op, FilterOp):
        try:
            ast = expressions.parse(op.expr)
        except expressions.ExpressionError as exc:
            raise ValidationFailed(f"filter expression invalid: {exc}") from exc
        kept = []
        for row in result:
            try:
                keep = expressions.evaluate(ast, _row_context(row))
            except expressions.ExpressionError as exc:
                raise ValidationFailed(f"filter expression failed: {exc}") from exc
            if bool(keep):
                kept.append(row)
        return kept
    if isinstance(op, MapOp):
        try:
            asts = {name: expressions.parse(expr) for name, expr in op.fields.items()}
        except expressions.ExpressionError as exc:
            raise ValidationFailed(f"map expression invalid: {exc}") from exc
        mapped = []
        for row in result:
            ctx = _row_context(row)
            try:
                mapped.append({name: expressions.evaluate(ast, ctx) for name, ast in asts.items()})
            except expressions.ExpressionError as exc:
                raise ValidationFailed(f"map expression failed: {exc}") from exc
        return mapped
    if isinstance(op, CountOp):
        return len(result)
    if isinstance(op, SumOp):
        total = 0.0
        for row in result:
            value = row.get(op.field) if isinstance(row, dict) else None
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                total += value
        return total
    if isinstance(op, GroupByOp):
        groups: dict[tuple[Any, ...], list[Any]] = {}
        order: list[tuple[Any, ...]] = []
        for row in result:
            key = tuple(row.get(k) if isinstance(row, dict) else None for k in op.keys)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)
        grouped_output = []
        for key in order:
            rows = groups[key]
            entry: dict[str, Any] = dict(zip(op.keys, key, strict=True))
            for agg_name, agg_field in op.aggregates.items():
                numeric_values: list[float] = [
                    row[agg_field]
                    for row in rows
                    if isinstance(row, dict)
                    and isinstance(row.get(agg_field), (int, float))
                    and not isinstance(row.get(agg_field), bool)
                ]
                if agg_name == "count":
                    entry[agg_name] = len(rows)
                elif agg_name == "sum":
                    entry[agg_name] = sum(numeric_values)
                elif agg_name == "min":
                    entry[agg_name] = min(numeric_values) if numeric_values else None
                elif agg_name == "max":
                    entry[agg_name] = max(numeric_values) if numeric_values else None
                elif agg_name == "avg":
                    entry[agg_name] = (
                        (sum(numeric_values) / len(numeric_values)) if numeric_values else None
                    )
            grouped_output.append(entry)
        return grouped_output
    raise AssertionError(f"unhandled operation {op!r}")  # pragma: no cover


_: Block = TransformBlock()
