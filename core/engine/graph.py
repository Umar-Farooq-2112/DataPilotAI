"""Pure, DB-free helpers over a validated workflow `definition` (R3/R4/R8).

`WorkflowGraph` wraps the already-validated dict (copied verbatim into `runs.definition` at start,
R2) and answers the structural questions the engine needs while materializing steps: which node
starts the run, what a node's registered `NodeSpec` is, and which single node follows a completed
step given its branch. Workflows are trees of chains (validated by `core/workflows/validate.py`: at
most one incoming edge per node), so "next node" is always zero or one node, never a fan-out.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.blocks.base import NodeSpec
from core.blocks.registry import get_node
from core.workflows.schema import EdgeEntry, NodeEntry, WorkflowDefinition


class GraphError(Exception):
    """Raised when `definition` is structurally invalid. Should not happen for a definition that
    passed `core/workflows/validate.py`, but the engine checks defensively (fail closed)."""


@dataclass(frozen=True)
class WorkflowGraph:
    definition: WorkflowDefinition
    nodes_by_id: dict[str, NodeEntry]
    outgoing: dict[str, list[EdgeEntry]]
    incoming_count: dict[str, int]

    @property
    def trigger_type(self) -> str:
        return self.definition.trigger.type

    def node(self, node_id: str) -> NodeEntry:
        try:
            return self.nodes_by_id[node_id]
        except KeyError:
            raise GraphError(f"unknown node id {node_id!r}") from None

    def node_spec(self, node_id: str) -> NodeSpec:
        entry = self.node(node_id)
        spec = get_node(entry.type, entry.version)
        if spec is None:
            raise GraphError(f"unregistered node type {entry.type!r} v{entry.version}")
        return spec

    @property
    def start_node_id(self) -> str:
        starts = [node_id for node_id, count in self.incoming_count.items() if count == 0]
        if len(starts) != 1:
            raise GraphError(f"expected exactly one start node, found {len(starts)}")
        return starts[0]

    def next_node_id(self, node_id: str, *, branch: str | None) -> str | None:
        """The single node that follows `node_id` given the branch it completed with (R3).

        `branch` is `None` for an ordinary node (takes the one `when=None` edge, if any), the
        `condition` node's `"true"`/`"false"` output, or the `for_each` node's `"each"`/`"done"`
        edge selector (handled by the for_each-specific caller, not this generic lookup, because a
        for_each's "next node" depends on loop state, not just its own branch - see
        `core/engine/materialize.py`)."""
        for edge in self.outgoing.get(node_id, []):
            if edge.when == branch:
                return edge.to
        return None

    def each_edge_target(self, node_id: str) -> str | None:
        return self.next_node_id(node_id, branch="each")

    def done_edge_target(self, node_id: str) -> str | None:
        return self.next_node_id(node_id, branch="done")


def build_graph(definition: dict[str, Any]) -> WorkflowGraph:
    workflow = WorkflowDefinition.model_validate(definition)
    nodes_by_id = {node.id: node for node in workflow.nodes}
    outgoing: dict[str, list[EdgeEntry]] = {}
    incoming_count: dict[str, int] = dict.fromkeys(nodes_by_id, 0)
    for edge in workflow.edges:
        outgoing.setdefault(edge.from_, []).append(edge)
        if edge.to in incoming_count:
            incoming_count[edge.to] += 1
    return WorkflowGraph(
        definition=workflow,
        nodes_by_id=nodes_by_id,
        outgoing=outgoing,
        incoming_count=incoming_count,
    )


__all__ = ["WorkflowGraph", "build_graph", "GraphError"]
