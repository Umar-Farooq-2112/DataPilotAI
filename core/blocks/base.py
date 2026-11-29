"""The `Block` protocol, `NodeSpec` metadata and `StepContext` protocol from
`docs/architecture/overview.md` (R3).

`StepContext` is declared here as a protocol only: SPEC-007 implements it in the durable engine.
Block `run` methods defined by this spec (SPEC-006) are not implemented yet; they raise
`NotImplementedYet("SPEC-007")` so the engine spec can fill them in without changing the interface.
"""

from __future__ import annotations

import builtins
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

NodeKind = Literal["block", "trigger"]
NodeCategory = Literal["trigger", "data", "ai", "flow", "human", "output"]
SideEffect = Literal[
    "none",
    "reads_database",
    "writes_database",
    "calls_model",
    "sends_notification",
    "waits_for_human",
]


class NotImplementedYet(Exception):
    """Raised by a node's `run` before the spec that implements it lands.

    Every node defined in SPEC-006 raises `NotImplementedYet("SPEC-007")`; the durable engine
    (SPEC-007) replaces this with a real implementation without changing the `Block` interface.
    """

    def __init__(self, spec: str) -> None:
        super().__init__(f"not implemented until {spec}")
        self.spec = spec


class NodeSpec(BaseModel):
    """Catalog metadata for one registered node type+version (R3). Consumed by `GET /v1/nodes`,
    the JSON Schema generator (`make schemas`) and the node-doc generator (`make docs-nodes`)."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    type: str
    kind: NodeKind
    version: int
    category: NodeCategory
    display_name: str
    description: str
    side_effects: SideEffect
    # `builtins.type[...]` rather than bare `type[...]`: this class also declares a field
    # literally named `type` (the node's type string), which shadows the builtin `type` name
    # within this class body for static analysis purposes once declared.
    config_model: builtins.type[BaseModel]
    output_model: builtins.type[BaseModel]
    example: dict[str, Any]
    # SPEC-007 R14: internal nodes back platform-built workflows (analysis, builds, MCP writes,
    # SPEC-008/011/013). They are excluded from `GET /v1/nodes` and rejected in user workflows
    # (`unknown_node_type`); regular user-authored nodes leave this at its default.
    internal: bool = False


class StepResult(BaseModel):
    """What a node's `run` returns: its validated output plus whether it branched. SPEC-007 defines
    the full execution semantics; this is the minimal shape needed to type the `Block` protocol."""

    model_config = ConfigDict(frozen=True)

    output: dict[str, Any]
    branch: str | None = None


@runtime_checkable
class StepContext(Protocol):
    """What a node's `run` receives (R3): the database gateway, the LLM gateway, the idempotent
    side-effect wrapper, the current run and a logger. Implemented by the engine in SPEC-007
    (`core/engine/context.py`); `suspend`/`signal` back the suspension primitive (SPEC-007 R9),
    used by nodes implemented in later specs (`approval`, SPEC-009)."""

    @property
    def db(self) -> Any: ...

    @property
    def llm(self) -> Any: ...

    @property
    def run(self) -> Any: ...

    async def side_effect(
        self, kind: str, fingerprint: str, fn: Any, *, reconcile: Any = None
    ) -> Any: ...

    async def suspend(self, kind: str, ref: str, *, timeout: Any = None) -> None: ...  # noqa: ASYNC109

    @property
    def signal(self) -> dict[str, Any] | None: ...

    async def log(self, message: str, **fields: Any) -> None: ...


class Block(Protocol):
    """One node implementation (R3), matching `docs/architecture/overview.md` exactly."""

    type: str
    version: int
    config_schema: builtins.type[BaseModel]

    async def run(
        self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]
    ) -> StepResult: ...


class SqlChecker(Protocol):
    """Injectable SQL validation for `db_read`/`db_write` (R4). The default implementation parses
    with `sqlglot` and checks statement kind only; SPEC-007/SPEC-011 plug in the DB gateway's
    validator with `allowed_tables`. This spec must not import `core/db_gateway`."""

    async def check(self, sql: str, *, allowed_kinds: tuple[str, ...]) -> SqlCheckResult: ...


class SqlCheckResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ok: bool
    message: str | None = None
