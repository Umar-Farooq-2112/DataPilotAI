"""The `manual` trigger (R4): a user starts the run directly, optionally filling an input form
described by a JSON Schema. Registration and config/output models only (see `schedule.py`)."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from core.blocks.base import NodeSpec
from core.blocks.jsonschema_lite import structural_schema_error
from core.blocks.registry import register_node

MAX_INPUT_SCHEMA_BYTES = 20_000


class ManualConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_schema: dict[str, Any] | None = None

    @field_validator("input_schema")
    @classmethod
    def _valid_input_schema(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return value
        encoded = json.dumps(value)
        if len(encoded.encode("utf-8")) > MAX_INPUT_SCHEMA_BYTES:
            raise ValueError(f"input_schema exceeds {MAX_INPUT_SCHEMA_BYTES} bytes")
        error = structural_schema_error(value)
        if error is not None:
            raise ValueError(f"not a valid JSON Schema: {error}")
        return value


class ManualOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input: dict[str, Any] = {}


MANUAL_EXAMPLE: dict[str, Any] = {"input_schema": None}

NODE_SPEC = register_node(
    NodeSpec(
        type="manual",
        kind="trigger",
        version=1,
        category="trigger",
        display_name="Manual",
        description="Started directly by a user, with an optional input form.",
        side_effects="none",
        config_model=ManualConfig,
        output_model=ManualOutput,
        example=MANUAL_EXAMPLE,
    )
)
