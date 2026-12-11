"""`ToolSpec` (SPEC-013 R2): the typed, parameterized shape every MCP tool is stored and run as.

Tools never carry free-form SQL: `sql` is a single statement with bound `:name` placeholders,
`params_schema` is a strict JSON Schema (`additionalProperties: false`, typed properties), and
`tables` names exactly what the statement may touch - checked against the endpoint's table scope
at creation time (`core/channels/mcp/generator.py`/`apps/api/routes/mcp_endpoints.py`), not here
(a `ToolSpec` alone doesn't know its endpoint's scope).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
WRITE_POLICY_PATTERN = r"^(auto|always|auto_if_rows_under:\d+)$"
MAX_READ_ROWS = 500
DEFAULT_READ_ROWS = 50
MAX_QUERY_TOOL_ROWS = 200

_SECRET_NAME_RE = re.compile(r"password|token|secret|api_key", re.IGNORECASE)


def is_secret_column_name(name: str) -> bool:
    """R3: output columns whose *name* matches a secret term are excluded regardless of any
    knowledge-map PII flag."""
    return bool(_SECRET_NAME_RE.search(name))


class StepRef(BaseModel):
    """A value taken from an earlier statement's RETURNING column (SPEC-022 R2)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    step: int = Field(ge=1)
    column: str


class WriteStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sql: str = Field(min_length=1)
    refs: dict[str, StepRef] = Field(default_factory=dict)


class ToolEffects(BaseModel):
    """What a write tool can do, computed from its statements at creation (SPEC-022 R4)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kinds: tuple[Literal["insert", "update", "delete"], ...]
    tables_written: tuple[str, ...]
    multi_statement: bool
    multi_row: bool
    cascades_to: tuple[str, ...]

    @model_validator(mode="before")
    @classmethod
    def _drop_legacy_undo(cls, data: object) -> object:
        # Scopes stored before ADR-022 carry an `undo` flag; ignore it.
        if isinstance(data, dict) and "undo" in data:
            return {k: v for k, v in data.items() if k != "undo"}
        return data


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=NAME_PATTERN)
    description: str = Field(max_length=500)
    kind: str = Field(pattern=r"^(read|write)$")
    sql: str = ""
    steps: tuple[WriteStep, ...] = ()
    params_schema: dict[str, object] = Field(default_factory=lambda: _empty_object_schema())
    tables: tuple[str, ...] = Field(default_factory=tuple)
    max_rows: int = Field(default=DEFAULT_READ_ROWS, ge=1, le=MAX_READ_ROWS)
    columns: tuple[str, ...] = Field(default_factory=tuple)
    write_policy: str = Field(default="always", pattern=WRITE_POLICY_PATTERN)
    enabled: bool = True
    effects: ToolEffects | None = None

    @field_validator("params_schema")
    @classmethod
    def _check_params_schema(cls, value: dict[str, object]) -> dict[str, object]:
        if value.get("type") != "object":
            raise ValueError("params_schema must be a JSON Schema object")
        if value.get("additionalProperties") is not False:
            raise ValueError("params_schema must set additionalProperties: false")
        properties = value.get("properties", {})
        if not isinstance(properties, dict):
            raise ValueError("params_schema.properties must be an object")
        for prop_name, prop_schema in properties.items():
            if not isinstance(prop_schema, dict):
                raise ValueError(f"params_schema.properties.{prop_name} must be an object")
            prop_type = prop_schema.get("type")
            if prop_type == "string" and "maxLength" not in prop_schema:
                raise ValueError(f"params_schema.properties.{prop_name} needs maxLength")
            if prop_type in ("integer", "number") and not (
                "minimum" in prop_schema or "maximum" in prop_schema
            ):
                raise ValueError(f"params_schema.properties.{prop_name} needs minimum/maximum")
        return value

    @model_validator(mode="after")
    def _check_write_policy_threshold(self) -> ToolSpec:
        if self.write_policy.startswith("auto_if_rows_under:"):
            if int(self.write_policy.split(":", 1)[1]) < 1:
                raise ValueError("auto_if_rows_under:N requires N >= 1")
        if bool(self.sql) == bool(self.steps):
            raise ValueError("exactly one of sql or steps must be set")
        if self.steps and (self.kind != "write" or len(self.steps) < 2):
            raise ValueError("steps requires a write tool with at least 2 statements; use sql")
        if self.kind == "write" and not self.columns:
            pass  # write tools may have no output columns (e.g. plain UPDATE)
        return self

    def statements(self) -> tuple[WriteStep, ...]:
        """The statements to run, in order: `steps`, or the single `sql` as one step."""
        return self.steps or (WriteStep(sql=self.sql),)


def tool_spec_from_scope_entry(entry: dict[str, Any]) -> ToolSpec:
    """Parses one `endpoint.scope["tools"]` entry back into a `ToolSpec`. Entries are a `ToolSpec`
    dump with a "warnings" key tacked on for the UI (`apps/api/routes/mcp_endpoints.py`'s
    `_tool_out`) - `ToolSpec` is `extra="forbid"`, so that key must be stripped before re-parsing,
    here and in `apps/mcp/dispatch.py` (both need the same parse; neither app layer owns it)."""
    return ToolSpec.model_validate({k: v for k, v in entry.items() if k != "warnings"})


def _empty_object_schema() -> dict[str, object]:
    return {"type": "object", "properties": {}, "additionalProperties": False, "required": []}


def normalize_params_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Tightens a hand-written/suggestion-derived/LLM-drafted `params_schema` to `ToolSpec`'s
    required shape (`additionalProperties: false`, typed/bounded properties) when it isn't already
    (an untyped property - `{}` - becomes a bounded string). Shared by
    `apps/api/routes/mcp_endpoints.py` (hand-written tools) and `core/channels/mcp/synthesize.py`
    (LLM-drafted tools) so neither re-implements this.

    An omitted `required` key defaults to `[]` (nothing required), per JSON Schema semantics - NOT
    to every declared property. A generator that wants a property mandatory must say so explicitly
    (`entity_lookup_tool`/`status_update_tool` already do, for their primary-key columns)."""
    properties = dict(schema.get("properties", {}))
    for name, prop in list(properties.items()):
        if not isinstance(prop, dict) or not prop:
            properties[name] = {"type": "string", "maxLength": 255}
        elif prop.get("type") == "string" and "maxLength" not in prop:
            properties[name] = {**prop, "maxLength": 255}
        elif prop.get("type") in ("integer", "number") and not (
            "minimum" in prop or "maximum" in prop
        ):
            properties[name] = {**prop, "minimum": -(2**63), "maximum": 2**63 - 1}
    return {
        "type": "object",
        "properties": properties,
        "required": schema.get("required", []),
        "additionalProperties": False,
    }


__all__ = [
    "NAME_PATTERN",
    "WRITE_POLICY_PATTERN",
    "MAX_READ_ROWS",
    "DEFAULT_READ_ROWS",
    "MAX_QUERY_TOOL_ROWS",
    "StepRef",
    "WriteStep",
    "ToolEffects",
    "ToolSpec",
    "is_secret_column_name",
    "normalize_params_schema",
    "tool_spec_from_scope_entry",
]
