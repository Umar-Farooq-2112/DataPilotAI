"""Tiny, dependency-free helpers shared by `core/engine` (the hot materialization path) and
`core/practice/report.py`, kept in their own module so importing them never pulls in the heavier
`core/practice/report.py` (cost/undo/approval models) or `core/practice/target.py` (connectors)."""

from __future__ import annotations

from typing import Any, Protocol


class _RunLike(Protocol):
    mode: str
    definition: dict[str, Any]


def _practice_prepare_config(run: _RunLike) -> dict[str, Any] | None:
    for node in run.definition.get("nodes", []):
        if node.get("type") == "_practice_prepare":
            config = node.get("config", {})
            return config if isinstance(config, dict) else {}
    return None


def practice_limit_items(run: _RunLike) -> int | None:
    """The `limit_items` a practice run was started with, read back from the spliced
    `_practice_prepare` node's config in `run.definition` (R6)."""
    config = _practice_prepare_config(run)
    if config is None:
        return None
    value = config.get("limit_items")
    return int(value) if value is not None else None


def practice_llm_mode(run: _RunLike) -> str:
    """`"real"` or `"fake"` (R6), defaulting to `"real"` for any run that isn't practice mode or
    has no `_practice_prepare` node."""
    config = _practice_prepare_config(run)
    if config is None:
        return "real"
    return str(config.get("llm_mode", "real"))


__all__ = ["practice_limit_items", "practice_llm_mode"]
