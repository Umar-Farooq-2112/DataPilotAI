"""`schema_version` migrations (R8): `migrate(definition) -> definition` upgrades any older
`schema_version` to the latest, one registered step at a time. Importing this package registers
every step, including the test-only 0->1 fixture that proves the framework works (v1 workflows
always start at `schema_version: 1`; there is no real historical "version 0" format)."""

from core.workflows.migrations import fixture_v0_to_v1 as _fixture_v0_to_v1  # noqa: F401,E402
from core.workflows.migrations.framework import latest_schema_version, migrate, migration_step

__all__ = ["migrate", "migration_step", "latest_schema_version"]
