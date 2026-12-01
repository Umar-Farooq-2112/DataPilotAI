"""Unit tests for `apps.api.routes.practice`'s pure splicing logic (R6): no database needed."""

from apps.api.routes.practice import PracticeRunRequest, splice_practice_prepare

_LIMITS = {"max_tables": 40, "max_rows_per_table": 50_000, "max_rows_total": 500_000}


def _definition() -> dict:
    return {
        "schema_version": 1,
        "name": "stuck orders",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {
                "id": "find",
                "type": "db_read",
                "version": 1,
                "config": {"sql": "SELECT * FROM orders"},
            },
            {
                "id": "update",
                "type": "db_write",
                "version": 1,
                "config": {"sql": "UPDATE orders SET status = 'x' WHERE id = :id"},
            },
        ],
        "edges": [{"from": "find", "to": "update"}],
    }


def test_splice_adds_practice_prepare_ahead_of_the_start_node() -> None:
    spliced = splice_practice_prepare(_definition(), body=PracticeRunRequest(), **_LIMITS)
    node_types = [n["type"] for n in spliced["nodes"]]
    assert node_types[0] == "_practice_prepare"
    assert spliced["nodes"][0]["id"] == "practice_prepare"
    assert spliced["edges"][0] == {"from": "practice_prepare", "to": "find"}


def test_splice_collects_sql_from_db_read_and_db_write_nodes() -> None:
    spliced = splice_practice_prepare(_definition(), body=PracticeRunRequest(), **_LIMITS)
    statements = spliced["nodes"][0]["config"]["sql_statements"]
    assert "SELECT * FROM orders" in statements
    assert "UPDATE orders SET status = 'x' WHERE id = :id" in statements


def test_splice_carries_request_options_into_prepare_config() -> None:
    body = PracticeRunRequest(limit_items=10, llm="fake", large_table_policy="recent")
    spliced = splice_practice_prepare(_definition(), body=body, **_LIMITS)
    config = spliced["nodes"][0]["config"]
    assert config["limit_items"] == 10
    assert config["llm_mode"] == "fake"
    assert config["large_table_policy"] == "recent"
    assert config["max_tables"] == 40


def test_splice_does_not_mutate_the_original_definition() -> None:
    definition = _definition()
    original_node_count = len(definition["nodes"])
    splice_practice_prepare(definition, body=PracticeRunRequest(), **_LIMITS)
    assert len(definition["nodes"]) == original_node_count


def test_splice_rejects_a_workflow_with_no_single_start_node() -> None:
    import pytest

    from apps.api.errors import ApiError

    definition = _definition()
    definition["edges"] = []  # both nodes are now "start" nodes
    with pytest.raises(ApiError):
        splice_practice_prepare(definition, body=PracticeRunRequest(), **_LIMITS)
