"""R3/R4/R8: `WorkflowGraph` structural lookups, pure and DB-free."""

import pytest

from core.engine.graph import GraphError, build_graph

SIMPLE_DEFINITION = {
    "schema_version": 1,
    "name": "simple",
    "trigger": {"type": "manual", "config": {}},
    "nodes": [
        {"id": "find", "type": "db_read", "version": 1, "config": {"sql": "SELECT 1"}},
        {
            "id": "check",
            "type": "condition",
            "version": 1,
            "config": {"expr": "find.row_count > 0"},
        },
        {
            "id": "notify_ok",
            "type": "notify",
            "version": 1,
            "config": {"channel": "in_app", "title": "ok", "message": "ok"},
        },
    ],
    "edges": [
        {"from": "find", "to": "check"},
        {"from": "check", "to": "notify_ok", "when": "true"},
    ],
}

FOR_EACH_DEFINITION = {
    "schema_version": 1,
    "name": "loop",
    "trigger": {"type": "manual", "config": {}},
    "nodes": [
        {"id": "find", "type": "db_read", "version": 1, "config": {"sql": "SELECT 1"}},
        {"id": "each", "type": "for_each", "version": 1, "config": {"items": "find.rows"}},
        {
            "id": "xform",
            "type": "transform",
            "version": 1,
            "config": {"source": "each.item", "operations": [{"op": "count"}]},
        },
        {
            "id": "notify_done",
            "type": "notify",
            "version": 1,
            "config": {"channel": "in_app", "title": "done", "message": "done"},
        },
    ],
    "edges": [
        {"from": "find", "to": "each"},
        {"from": "each", "to": "xform", "when": "each"},
        {"from": "each", "to": "notify_done", "when": "done"},
    ],
}


def test_start_node_id_is_the_only_node_with_no_incoming_edge() -> None:
    graph = build_graph(SIMPLE_DEFINITION)
    assert graph.start_node_id == "find"


def test_next_node_id_follows_the_one_when_none_edge() -> None:
    graph = build_graph(SIMPLE_DEFINITION)
    assert graph.next_node_id("find", branch=None) == "check"


def test_next_node_id_picks_the_matching_condition_branch() -> None:
    graph = build_graph(SIMPLE_DEFINITION)
    assert graph.next_node_id("check", branch="true") == "notify_ok"
    assert graph.next_node_id("check", branch="false") is None


def test_each_and_done_edge_targets() -> None:
    graph = build_graph(FOR_EACH_DEFINITION)
    assert graph.each_edge_target("each") == "xform"
    assert graph.done_edge_target("each") == "notify_done"


def test_node_spec_resolves_registered_type_and_version() -> None:
    graph = build_graph(SIMPLE_DEFINITION)
    spec = graph.node_spec("check")
    assert spec.type == "condition"


def test_node_raises_graph_error_for_unknown_id() -> None:
    graph = build_graph(SIMPLE_DEFINITION)
    with pytest.raises(GraphError):
        graph.node("missing")


def test_node_spec_raises_graph_error_for_unregistered_type() -> None:
    definition = {
        **SIMPLE_DEFINITION,
        "nodes": [
            {"id": "x", "type": "not_a_real_node", "version": 1, "config": {}},
        ],
        "edges": [],
    }
    graph = build_graph(definition)
    with pytest.raises(GraphError):
        graph.node_spec("x")
