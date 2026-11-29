"""The versioned workflow JSON model (R1), Pydantic v2.

Named `schema.py`, not `models.py`: `core/workflows/models.py` already holds the SQLAlchemy ORM
model for the platform's `workflows` table (SPEC-002); this is a different thing (the JSON format
a workflow *definition* is written in) and reusing the filename would silently shadow or collide
with that module. See the SPEC-006 implementation note for this naming decision.

Node and trigger configs are kept as plain `dict[str, Any]` here (not a discriminated union of all
11 config models): `core/workflows/validate.py` resolves each node's registered `config_model` from
`core/blocks/registry.py` and validates its `config` dict against it, which is what produces the
specific `unsupported_version` error code (a Pydantic-level union would just fail generically).
`make schemas` (`core/workflows/schema_gen.py`) embeds every node's precise config/output schema
into `workflow.schema.json` via `$defs` for tooling.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

NODE_ID_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"

MAX_NODES = 50
MAX_EDGES = 60
MAX_JSON_BYTES = 256_000


class TriggerEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["schedule", "manual"]
    config: dict[str, object] = Field(default_factory=dict)


class BudgetEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    max_usd_per_run: float = Field(gt=0)


class NodeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=NODE_ID_PATTERN)
    type: str
    version: int = Field(ge=1)
    config: dict[str, object] = Field(default_factory=dict)
    label: str | None = None


class EdgeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    from_: str = Field(alias="from")
    to: str
    when: str | None = None


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=100)
    description: str | None = None
    trigger: TriggerEntry
    budget: BudgetEntry | None = None
    nodes: list[NodeEntry]
    edges: list[EdgeEntry]


__all__ = [
    "NODE_ID_PATTERN",
    "MAX_NODES",
    "MAX_EDGES",
    "MAX_JSON_BYTES",
    "TriggerEntry",
    "BudgetEntry",
    "NodeEntry",
    "EdgeEntry",
    "WorkflowDefinition",
]
