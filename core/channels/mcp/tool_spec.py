"""`ToolSpec` (SPEC-013 R2): the typed, parameterized shape every MCP tool is stored and run as.

Tools never carry free-form SQL: `sql` is a single statement with bound `:name` placeholders,
`params_schema` is a strict JSON Schema (`additionalProperties: false`, typed properties), and
`tables` names exactly what the statement may touch - checked against the endpoint's table scope
at creation time (`core/channels/mcp/generator.py`/`apps/api/routes/mcp_endpoints.py`), not here
(a `ToolSpec` alone doesn't know its endpoint's scope).
"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
WRITE_POLICY_PATTERN = r"^(always|auto_if_rows_under:\d+)$"
MAX_READ_ROWS = 500
DEFAULT_READ_ROWS = 50
MAX_QUERY_TOOL_ROWS = 200
MAX_AUTO_ROWS_THRESHOLD = 10

_SECRET_NAME_RE = re.compile(r"password|token|secret|api_key", re.IGNORECASE)


def is_secret_column_name(name: str) -> bool:
    """R3: output columns whose *name* matches a secret term are excluded regardless of any
    knowledge-map PII flag."""
    return bool(_SECRET_NAME_RE.search(name))


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(pattern=NAME_PATTERN)
    description: str = Field(max_length=500)
    kind: str = Field(pattern=r"^(read|write)$")
    sql: str = Field(min_length=1)
    params_schema: dict[str, object] = Field(default_factory=lambda: _empty_object_schema())
    tables: tuple[str, ...] = Field(default_factory=tuple)
    max_rows: int = Field(default=DEFAULT_READ_ROWS, ge=1, le=MAX_READ_ROWS)
    columns: tuple[str, ...] = Field(default_factory=tuple)
    write_policy: str = Field(default="always", pattern=WRITE_POLICY_PATTERN)
    enabled: bool = True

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
            n = int(self.write_policy.split(":", 1)[1])
            if not (1 <= n <= MAX_AUTO_ROWS_THRESHOLD):
                raise ValueError("auto_if_rows_under:N requires N between 1 and 10")
        if self.kind == "write" and not self.columns:
            pass  # write tools may have no output columns (e.g. plain UPDATE)
        return self


def _empty_object_schema() -> dict[str, object]:
    return {"type": "object", "properties": {}, "additionalProperties": False, "required": []}


__all__ = [
    "NAME_PATTERN",
    "WRITE_POLICY_PATTERN",
    "MAX_READ_ROWS",
    "DEFAULT_READ_ROWS",
    "MAX_QUERY_TOOL_ROWS",
    "MAX_AUTO_ROWS_THRESHOLD",
    "ToolSpec",
    "is_secret_column_name",
]
