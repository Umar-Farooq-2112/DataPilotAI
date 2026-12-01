"""Unit tests for the pure helpers in `core.connectors.postgres.admin` and `.practice_copy`
(SPEC-012 R1/R2/R10): no database needed."""

import pytest

from core.connectors.postgres import admin
from core.connectors.postgres.practice_copy import scratch_db_name


def test_parse_admin_url() -> None:
    info = admin.parse_admin_url("postgresql://dp_admin:dp_admin@practice-db:5432/postgres")
    assert info.host == "practice-db"
    assert info.port == 5432
    assert info.user == "dp_admin"
    assert info.password == "dp_admin"
    assert info.maintenance_db == "postgres"


def test_scratch_conn_info_swaps_the_database() -> None:
    info = admin.parse_admin_url("postgresql://dp_admin:dp_admin@practice-db:5432/postgres")
    scratch = admin.scratch_conn_info(info, dbname="dp_practice_abc123")
    assert scratch.maintenance_db == "dp_practice_abc123"
    assert scratch.host == info.host
    assert scratch.user == info.user


def test_validate_scratch_name_accepts_well_formed_names() -> None:
    assert admin.validate_scratch_name("dp_practice_01jx8z") == "dp_practice_01jx8z"


@pytest.mark.parametrize("bad", ["Dp_Practice", "dp practice", "dp-practice", "1dp_practice", ""])
def test_validate_scratch_name_rejects_malformed_names(bad: str) -> None:
    with pytest.raises(admin.InvalidDatabaseName):
        admin.validate_scratch_name(bad)


def test_scratch_db_name_is_deterministic_and_lowercase() -> None:
    name = scratch_db_name("run_01JX8Z0000000000000000ABCD")
    assert name == "dp_practice_01jx8z0000000000000000abcd"
    # Idempotent: calling again for the same run id gives the exact same name (AC9).
    assert scratch_db_name("run_01JX8Z0000000000000000ABCD") == name
