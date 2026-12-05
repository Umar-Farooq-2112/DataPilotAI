import type { Edge, Node } from "@xyflow/react";

import { layoutNodes } from "./layout";
import { TRIGGER_NODE_ID, type WorkflowDefinition } from "./types";

export const WORKFLOW_NODE_TYPE = "workflowNode";
export const WORKFLOW_EDGE_TYPE = "workflowEdge";

export interface WorkflowNodeData extends Record<string, unknown> {
  isTrigger: boolean;
  label: string;
  typeName: string;
  summary: string;
  errored: boolean;
  /** R14: the latest run's step status for this node, when a run is selected in the debug
   * drawer — drives the execution-status ring/badge on the card. `null`/absent outside a
   * selected run or for a node the selected run never reached. */
  execStatus?: string | null;
}

export interface WorkflowEdgeData extends Record<string, unknown> {
  when: string | null;
}

/** Converts `definition` into React Flow nodes/edges, synthesizing the fixed trigger card as the
 * dagre root (R7), and laying everything out top-to-bottom (R1). `erroredNodeIds` highlights
 * validation failures tied to a specific node (R6). `nodeStatuses` (R14) overlays a selected run's
 * per-node step status, keyed by `node_id`. */
export function definitionToFlow(
  definition: WorkflowDefinition,
  erroredNodeIds: ReadonlySet<string>,
  nodeStatuses?: ReadonlyMap<string, string>,
): { nodes: Node<WorkflowNodeData>[]; edges: Edge<WorkflowEdgeData>[] } {
  const triggerNode: Node<WorkflowNodeData> = {
    id: TRIGGER_NODE_ID,
    type: WORKFLOW_NODE_TYPE,
    position: { x: 0, y: 0 },
    deletable: false,
    data: {
      isTrigger: true,
      label: "Start",
      typeName: definition.trigger.type,
      summary: `${definition.trigger.type} trigger`,
      errored: erroredNodeIds.has(TRIGGER_NODE_ID),
    },
  };

  const blockNodes: Node<WorkflowNodeData>[] = definition.nodes.map((n) => ({
    id: n.id,
    type: WORKFLOW_NODE_TYPE,
    position: { x: 0, y: 0 },
    data: {
      isTrigger: false,
      label: n.label ?? n.type,
      typeName: n.type,
      summary: `${n.type} (${n.id})`,
      errored: erroredNodeIds.has(n.id),
      execStatus: nodeStatuses?.get(n.id) ?? null,
    },
  }));

  const incoming = new Set(definition.edges.map((e) => e.to));
  const starts = definition.nodes.filter((n) => !incoming.has(n.id));

  const edges: Edge<WorkflowEdgeData>[] = [
    ...starts.map((n) => ({
      id: `${TRIGGER_NODE_ID}->${n.id}`,
      source: TRIGGER_NODE_ID,
      target: n.id,
      type: WORKFLOW_EDGE_TYPE,
      data: { when: null },
    })),
    ...definition.edges.map((e) => ({
      id: `${e.from}->${e.to}`,
      source: e.from,
      target: e.to,
      type: WORKFLOW_EDGE_TYPE,
      data: { when: e.when ?? null },
    })),
  ];

  const nodes = layoutNodes([triggerNode, ...blockNodes], edges);
  return { nodes, edges };
}
