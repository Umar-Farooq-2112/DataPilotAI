"""R8/AC15: the migration framework, with a test-only fixture proving a 0->1 upgrade."""

import pytest

from core.workflows.migrations import latest_schema_version, migrate
from core.workflows.migrations.framework import MigrationError
from core.workflows.validate import validate


async def test_0_to_1_migration_fixture() -> None:
    old = {
        "schema_version": 0,
        "name": "Old format",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {
                "id": "tell",
                "type": "notify",
                "version": 1,
                "config": {"channel": "in_app", "title": "t", "message": "m"},
            }
        ],
        "edges": [],
    }
    migrated = migrate(old)
    assert migrated["schema_version"] == latest_schema_version()
    report = await validate(migrated)
    assert report.valid is True, report.errors


def test_migrate_is_a_no_op_at_the_latest_version() -> None:
    definition = {"schema_version": 1, "name": "x"}
    assert migrate(definition) == definition


def test_migrate_rejects_a_non_integer_schema_version() -> None:
    with pytest.raises(MigrationError):
        migrate({"schema_version": "one"})


def test_migrate_rejects_a_newer_than_supported_version() -> None:
    with pytest.raises(MigrationError):
        migrate({"schema_version": 999})


def test_migrate_rejects_an_unregistered_step() -> None:
    with pytest.raises(MigrationError):
        migrate({"schema_version": -5})
