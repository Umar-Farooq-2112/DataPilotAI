"""Unit tests for tools/kb_eval/databases.py (SPEC-020 R3): the dev/test database registry."""

import pytest

from tools.kb_eval.databases import AVAILABLE_DATABASES, get_database


def test_dev_databases_present() -> None:
    names = {db.name for db in AVAILABLE_DATABASES if db.split == "dev"}
    assert names == {"datapilot_store_small", "pagila"}


def test_test_databases_present() -> None:
    names = {db.name for db in AVAILABLE_DATABASES if db.split == "test" and db.available}
    assert names == {"chinook", "airlines"}


def test_not_available_databases_are_marked() -> None:
    tpch = get_database("tpch")
    assert tpch.available is False


def test_get_database_unknown_name_raises() -> None:
    with pytest.raises(KeyError):
        get_database("does_not_exist")


def test_get_database_returns_matching_spec() -> None:
    db = get_database("pagila")
    assert db.name == "pagila"
    assert db.split == "dev"
    assert db.available is True
