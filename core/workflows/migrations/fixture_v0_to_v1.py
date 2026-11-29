"""Test-only fixture migration (R8/AC15) proving the framework works end to end. There is no real
"schema_version: 0" workflow format in v1 — every real workflow starts at 1 — so this step only
exists so `tests/unit/workflows/test_migrations.py` has a 0->1 upgrade to exercise."""

from __future__ import annotations

from typing import Any

from core.workflows.migrations.framework import migration_step


@migration_step(0)
def migrate_0_to_1(definition: dict[str, Any]) -> dict[str, Any]:
    result = dict(definition)
    result["schema_version"] = 1
    return result
