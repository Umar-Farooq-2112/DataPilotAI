"""Shared field types used by node config models (R4/R6).

A `Path` field (`for_each.items`, `transform.source`, `decide.input`, every value of
`ai_step.inputs`) accepts only a path string, syntax-checked here with a regex; the deeper
*semantic* check (is the root in scope, is the first field declared) is
`core/workflows/validate.py`'s job, driven by `core/workflows/expressions.py`'s `Scope`/`check`.

A `params` map (`db_read.params`, `db_write.params`) holds, per key, either a **literal** (any plain
JSON value) or a **reference**, written as `{"path": "..."}` — see `is_path_ref`.
"""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import Field

# A path's root is a node id (`^[a-z][a-z0-9_]{0,39}$`) or the literal `trigger`; further segments
# are `.field` or `[index]`, repeated.
PATH_PATTERN = r"^[a-z][a-z0-9_]{0,39}(\.[A-Za-z_][A-Za-z0-9_]*|\[[0-9]+\])*$"

PathStr = Annotated[str, Field(pattern=PATH_PATTERN, min_length=1, max_length=200)]


def is_path_ref(value: Any) -> str | None:
    """Return the path text if `value` is a `params` reference object `{"path": "..."}`, else
    `None` (meaning `value` is a literal)."""
    if isinstance(value, dict) and set(value.keys()) == {"path"} and isinstance(value["path"], str):
        return value["path"]
    return None
