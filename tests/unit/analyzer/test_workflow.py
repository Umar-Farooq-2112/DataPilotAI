"""Unit test for `core/analyzer/workflow.py` (SPEC-008 R1): the code-built analysis workflow is a
structurally valid `WorkflowGraph` with every internal kb_* node resolvable."""

from __future__ import annotations

from core.analyzer.workflow import build_analysis_workflow
from core.blocks.registry import get_node
from core.engine.graph import build_graph


def test_definition_builds_a_valid_graph() -> None:
    definition = build_analysis_workflow()
    graph = build_graph(definition)
    assert graph.start_node_id == "snapshot"


def test_every_node_type_is_registered_and_internal() -> None:
    definition = build_analysis_workflow()
    for node in definition["nodes"]:
        spec = get_node(node["type"], node["version"])
        assert spec is not None, f"{node['type']} v{node['version']} not registered"
        if node["type"] != "for_each":
            assert spec.internal is True


def test_for_each_each_and_done_edges() -> None:
    definition = build_analysis_workflow()
    graph = build_graph(definition)
    assert graph.each_edge_target("profile_loop") == "profile_table"
    assert graph.done_edge_target("profile_loop") == "meanings"


def test_chain_order_after_the_loop() -> None:
    definition = build_analysis_workflow()
    graph = build_graph(definition)
    assert graph.next_node_id("meanings", branch=None) == "relationships"
    assert graph.next_node_id("relationships", branch=None) == "rules"
    assert graph.next_node_id("rules", branch=None) == "trends"
    assert graph.next_node_id("trends", branch=None) == "persist"
    assert graph.next_node_id("persist", branch=None) is None
