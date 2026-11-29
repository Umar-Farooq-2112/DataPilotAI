"""The migration framework (R8): a registry of `schema_version -> schema_version + 1` steps, and
`migrate()`, which applies them in order until the definition reaches the latest version."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

MigrationFn = Callable[[dict[str, Any]], dict[str, Any]]

_STEPS: dict[int, MigrationFn] = {}
_LATEST = 1


class MigrationError(Exception):
    pass


def migration_step(from_version: int) -> Callable[[MigrationFn], MigrationFn]:
    def decorator(fn: MigrationFn) -> MigrationFn:
        if from_version in _STEPS:
            raise MigrationError(
                f"a migration step from schema_version {from_version} is already registered"
            )
        _STEPS[from_version] = fn
        return fn

    return decorator


def latest_schema_version() -> int:
    return _LATEST


def migrate(definition: dict[str, Any]) -> dict[str, Any]:
    current = dict(definition)
    version = current.get("schema_version")
    if not isinstance(version, int):
        raise MigrationError("schema_version must be an integer")
    target = latest_schema_version()
    if version > target:
        raise MigrationError(
            f"schema_version {version} is newer than the latest supported ({target})"
        )
    while version < target:
        step = _STEPS.get(version)
        if step is None:
            raise MigrationError(f"no migration step registered from schema_version {version}")
        current = step(current)
        new_version = current.get("schema_version")
        if not isinstance(new_version, int) or new_version <= version:
            raise MigrationError(f"migration step from {version} did not advance schema_version")
        version = new_version
    return current
