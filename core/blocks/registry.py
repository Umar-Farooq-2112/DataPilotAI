"""The node registry: every `(type, version)` pair registers exactly one `NodeSpec` (R3), for both
`kind="block"` nodes (defined here, in `core/blocks/`) and `kind="trigger"` nodes (defined in
`core/triggers/`, which import `register_node` from this module). Registering a duplicate raises
at import time, so a second implementation of the same `(type, version)` fails the first time
anything imports this module.

`REGISTERED_BLOCK_TYPES` is consumed by `tools/docs_check/node_provider_coverage.py` (checker 6):
every registered node type (block or trigger) needs a doc at `docs/workflow/nodes/<type>.md`. The
name predates triggers being registered here too (SPEC-001); it is kept for that checker's import.
"""

from __future__ import annotations

from core.blocks.base import NodeSpec


class DuplicateNodeType(Exception):
    """Raised when a second node registers the same `(type, version)` pair."""


NODE_REGISTRY: dict[tuple[str, int], NodeSpec] = {}


def register_node(spec: NodeSpec) -> NodeSpec:
    key = (spec.type, spec.version)
    if key in NODE_REGISTRY:
        raise DuplicateNodeType(
            f"node type {spec.type!r} version {spec.version} already registered"
        )
    NODE_REGISTRY[key] = spec
    return spec


def get_node(type_: str, version: int) -> NodeSpec | None:
    return NODE_REGISTRY.get((type_, version))


def list_nodes() -> list[NodeSpec]:
    return sorted(NODE_REGISTRY.values(), key=lambda spec: (spec.kind, spec.type, spec.version))


# Import every node definition module for its registration side effect. Order: blocks, then
# triggers. core/triggers/*.py imports `register_node` from this (already-partially-initialized)
# module, which works because `register_node` is defined above this point. Each import is on its
# own line with its own `noqa`: a multi-name `from X import (a, b, c)` with one `noqa` on the
# opening line is not reliably recognized by `ruff --fix` as covering every name, which has
# silently deleted "unused" imports here before — keep these one per line.
import core.analyzer.nodes as _analyzer_nodes  # noqa: E402,F401
import core.blocks.ai_step as _ai_step  # noqa: E402,F401
import core.blocks.approval as _approval  # noqa: E402,F401
import core.blocks.condition as _condition  # noqa: E402,F401
import core.blocks.db_read as _db_read  # noqa: E402,F401
import core.blocks.db_write as _db_write  # noqa: E402,F401
import core.blocks.decide as _decide  # noqa: E402,F401
import core.blocks.for_each as _for_each  # noqa: E402,F401
import core.blocks.mcp_write as _mcp_write  # noqa: E402,F401
import core.blocks.notify as _notify  # noqa: E402,F401

# SPEC-007 R18: registers `_test_sleep`/`_test_effect`/`_test_fail` only when `APP_ENV=test` (the
# guard lives inside the module itself, not here, so this import is always safe to make).
import core.blocks.testing as _testing  # noqa: E402,F401
import core.blocks.transform as _transform  # noqa: E402,F401
import core.builder.nodes as _builder_nodes  # noqa: E402,F401
import core.triggers.manual as _manual  # noqa: E402,F401
import core.triggers.schedule as _schedule  # noqa: E402,F401

REGISTERED_BLOCK_TYPES: list[str] = sorted(
    {spec.type for spec in NODE_REGISTRY.values() if not spec.internal}
)
