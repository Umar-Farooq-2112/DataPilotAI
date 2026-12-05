"use client";

import "@xyflow/react/dist/style.css";

import { useCallback, useMemo, useState } from "react";

import {
  Background,
  Controls,
  ReactFlow,
  type Connection,
  type Edge,
  type Node,
  type NodeTypes,
  type EdgeTypes,
} from "@xyflow/react";

import type { NodeCatalogEntry } from "@/lib/api-client/nodes";
import type { ValidateResponse } from "@/lib/api-client/agents";
import {
  addEdge as addWorkflowEdge,
  addNode as addWorkflowNode,
  deleteEdge as deleteWorkflowEdge,
  deleteNode as deleteWorkflowNode,
  updateEdgeWhen,
  updateNodeConfig,
  updateNodeLabel,
  updateTrigger,
} from "@/src/lib/workflow/mutations";
import { TRIGGER_NODE_ID, type TriggerEntry, type WorkflowDefinition } from "@/src/lib/workflow/types";
import {
  WORKFLOW_EDGE_TYPE,
  WORKFLOW_NODE_TYPE,
  definitionToFlow,
  type WorkflowNodeData,
} from "@/src/lib/workflow/toFlow";

import { NodeInspector, type InspectorSelection } from "./NodeInspector";
import { NodePalette, PALETTE_DRAG_MIME } from "./NodePalette";
import { WorkflowEdgeLine, type WorkflowEdgeLineData } from "./WorkflowEdgeLine";
import { WorkflowNodeCard } from "./WorkflowNodeCard";

const nodeTypes: NodeTypes = { [WORKFLOW_NODE_TYPE]: WorkflowNodeCard };
const edgeTypes: EdgeTypes = { [WORKFLOW_EDGE_TYPE]: WorkflowEdgeLine };

export interface WorkflowCanvasProps {
  definition: WorkflowDefinition;
  onChange: (next: WorkflowDefinition) => void;
  catalog: NodeCatalogEntry[];
  validation: ValidateResponse | null;
  /** R14: a selected run's per-node step status (`node_id` -> `StepOut.status`), overlaid on
   * each node card as a colored ring/badge. */
  nodeStatuses?: ReadonlyMap<string, string>;
  /** R14: when a run is selected in the debug drawer, clicking a node shows that step's real
   * input/output instead of opening the config inspector. */
  onExecutionNodeClick?: (nodeId: string) => void;
  /** R14: true while the settings drawer is open, so a node click doesn't pop the config
   * inspector on top of it (both are right-side overlays of the same size). */
  suppressInspector?: boolean;
}

/** Resolves validation issues to the node id(s) they're about, so the canvas can highlight them
 * (R6). Paths look like `nodes.3.config.sql` (index form, resolved against the live node list) or
 * may already carry the node id directly (e.g. a dangling edge's `edges.1.to`, which we match
 * against known node ids). */
function erroredNodeIds(
  validation: ValidateResponse | null,
  nodes: WorkflowDefinition["nodes"],
): Set<string> {
  const ids = new Set<string>();
  if (!validation) return ids;
  const nodeIds = new Set(nodes.map((n) => n.id));
  for (const issue of [...validation.errors, ...validation.warnings]) {
    const path = issue.path ?? "";
    const indexMatch = /^nodes[.[](\d+)/.exec(path);
    if (indexMatch) {
      const node = nodes[Number(indexMatch[1])];
      if (node) ids.add(node.id);
      continue;
    }
    for (const part of path.split(/[.[\]]/)) {
      if (nodeIds.has(part)) ids.add(part);
    }
  }
  return ids;
}

export function WorkflowCanvas({
  definition,
  onChange,
  catalog,
  validation,
  nodeStatuses,
  onExecutionNodeClick,
  suppressInspector,
}: WorkflowCanvasProps) {
  const [selection, setSelection] = useState<InspectorSelection | null>(null);

  const errored = useMemo(
    () => erroredNodeIds(validation, definition.nodes),
    [validation, definition.nodes],
  );

  const { nodes, edges } = useMemo(
    () => definitionToFlow(definition, errored, nodeStatuses),
    [definition, errored, nodeStatuses],
  );

  const edgesWithHandlers: Edge<WorkflowEdgeLineData>[] = useMemo(
    () =>
      edges.map((e) => ({
        ...e,
        data: {
          when: e.data?.when ?? null,
          onWhenChange: (when: string | null) => {
            if (e.source === TRIGGER_NODE_ID) return;
            onChange(updateEdgeWhen(definition, e.source, e.target, when));
          },
          onDelete:
            e.source === TRIGGER_NODE_ID
              ? undefined
              : () => onChange(deleteWorkflowEdge(definition, e.source, e.target)),
        },
      })),
    [edges, definition, onChange],
  );

  const onConnect = useCallback(
    (connection: Connection) => {
      if (!connection.source || !connection.target) return;
      onChange(addWorkflowEdge(definition, connection.source, connection.target));
    },
    [definition, onChange],
  );

  const onNodesDelete = useCallback(
    (deleted: Node[]) => {
      let next = definition;
      for (const n of deleted) {
        if (n.id === TRIGGER_NODE_ID) continue;
        next = deleteWorkflowNode(next, n.id);
      }
      if (next !== definition) onChange(next);
      setSelection((sel) =>
        sel?.kind === "node" && deleted.some((d) => d.id === sel.node.id) ? null : sel,
      );
    },
    [definition, onChange],
  );

  const onEdgesDelete = useCallback(
    (deleted: Edge[]) => {
      let next = definition;
      for (const e of deleted) {
        if (e.source === TRIGGER_NODE_ID) continue;
        next = deleteWorkflowEdge(next, e.source, e.target);
      }
      if (next !== definition) onChange(next);
    },
    [definition, onChange],
  );

  const onNodeClick = useCallback(
    (_: unknown, node: Node<WorkflowNodeData>) => {
      // R14: while a run is selected in the debug drawer, clicking a node shows its real step
      // input/output (via the page's drawer) instead of the config inspector. The trigger has no
      // step of its own, so it falls through to the normal inspector behavior.
      if (onExecutionNodeClick && node.id !== TRIGGER_NODE_ID) {
        onExecutionNodeClick(node.id);
        return;
      }
      if (suppressInspector) return;
      if (node.id === TRIGGER_NODE_ID) {
        setSelection({ kind: "trigger", trigger: definition.trigger });
      } else {
        const wfNode = definition.nodes.find((n) => n.id === node.id);
        if (wfNode) setSelection({ kind: "node", node: wfNode });
      }
    },
    [definition, onExecutionNodeClick, suppressInspector],
  );

  const onDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  }, []);

  const onDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      const type = e.dataTransfer.getData(PALETTE_DRAG_MIME);
      if (!type) return;
      const entry = catalog.find((c) => c.type === type);
      // Drop position isn't kept (dagre relayouts on every change, per R1's out-of-scope note),
      // so there's nothing to translate `screenToFlowPosition` into — the node is simply added.
      onChange(addWorkflowNode(definition, type, entry?.config_schema));
    },
    [catalog, definition, onChange],
  );

  // Keep the inspector's selected node/trigger in sync with the latest definition after an edit.
  const liveSelection: InspectorSelection | null = useMemo(() => {
    if (!selection) return null;
    if (selection.kind === "trigger") return { kind: "trigger", trigger: definition.trigger };
    const node = definition.nodes.find((n) => n.id === selection.node.id);
    return node ? { kind: "node", node } : null;
  }, [selection, definition]);

  return (
    <div className="flex h-full w-full overflow-hidden">
      <NodePalette entries={catalog} />
      <div
        className="relative flex-1 bg-background"
        onDragOver={onDragOver}
        onDrop={onDrop}
        data-testid="canvas-dropzone"
      >
        <ReactFlow
          nodes={nodes}
          edges={edgesWithHandlers}
          nodeTypes={nodeTypes}
          edgeTypes={edgeTypes}
          onConnect={onConnect}
          onNodesDelete={onNodesDelete}
          onEdgesDelete={onEdgesDelete}
          onNodeClick={onNodeClick}
          nodesConnectable
          fitView
        >
          <Background />
          <Controls />
        </ReactFlow>
        {liveSelection && (
          <NodeInspector
            selection={liveSelection}
            catalog={catalog}
            onChangeNodeConfig={(nodeId, config) => onChange(updateNodeConfig(definition, nodeId, config))}
            onChangeNodeLabel={(nodeId, label) => onChange(updateNodeLabel(definition, nodeId, label))}
            onDeleteNode={(nodeId) => {
              onChange(deleteWorkflowNode(definition, nodeId));
              setSelection(null);
            }}
            onChangeTrigger={(trigger: TriggerEntry) => onChange(updateTrigger(definition, trigger))}
            onClose={() => setSelection(null)}
          />
        )}
      </div>
    </div>
  );
}
