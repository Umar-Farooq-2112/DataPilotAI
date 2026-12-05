/** Pure, immutable mutations on a `WorkflowDefinition`, shared by every way of editing it (canvas
 * drag/connect/delete, the inspector form, and — for parity (R6) — the JSON tab, which edits the
 * exact same object these functions produce). */

import { defaultConfigFor, type JsonSchema } from "./schemaForm";
import { generateNodeId } from "./nodeId";
import { TRIGGER_NODE_ID, type TriggerEntry, type WorkflowDefinition, type WorkflowNode } from "./types";

export function addNode(
  definition: WorkflowDefinition,
  type: string,
  configSchema: JsonSchema | undefined,
): WorkflowDefinition {
  const id = generateNodeId(type, definition.nodes.map((n) => n.id));
  const node: WorkflowNode = {
    id,
    type,
    version: 1,
    config: configSchema ? defaultConfigFor(configSchema) : {},
  };
  return { ...definition, nodes: [...definition.nodes, node] };
}

export function addEdge(
  definition: WorkflowDefinition,
  from: string,
  to: string,
): WorkflowDefinition {
  if (from === TRIGGER_NODE_ID) return definition; // the trigger isn't a real edge source
  const exists = definition.edges.some((e) => e.from === from && e.to === to);
  if (exists) return definition;
  return { ...definition, edges: [...definition.edges, { from, to, when: null }] };
}

export function deleteEdge(
  definition: WorkflowDefinition,
  from: string,
  to: string,
): WorkflowDefinition {
  return {
    ...definition,
    edges: definition.edges.filter((e) => !(e.from === from && e.to === to)),
  };
}

/** Deletes a node and cascades to remove every edge incident to it (R4). The trigger card isn't
 * a real node and can't be deleted (R7) — callers should not invoke this with its id. */
export function deleteNode(definition: WorkflowDefinition, nodeId: string): WorkflowDefinition {
  return {
    ...definition,
    nodes: definition.nodes.filter((n) => n.id !== nodeId),
    edges: definition.edges.filter((e) => e.from !== nodeId && e.to !== nodeId),
  };
}

export function updateNodeConfig(
  definition: WorkflowDefinition,
  nodeId: string,
  config: Record<string, unknown>,
): WorkflowDefinition {
  return {
    ...definition,
    nodes: definition.nodes.map((n) => (n.id === nodeId ? { ...n, config } : n)),
  };
}

export function updateNodeLabel(
  definition: WorkflowDefinition,
  nodeId: string,
  label: string,
): WorkflowDefinition {
  return {
    ...definition,
    nodes: definition.nodes.map((n) =>
      n.id === nodeId ? { ...n, label: label || null } : n,
    ),
  };
}

export function updateEdgeWhen(
  definition: WorkflowDefinition,
  from: string,
  to: string,
  when: string | null,
): WorkflowDefinition {
  return {
    ...definition,
    edges: definition.edges.map((e) => (e.from === from && e.to === to ? { ...e, when } : e)),
  };
}

export function updateTrigger(
  definition: WorkflowDefinition,
  trigger: TriggerEntry,
): WorkflowDefinition {
  return { ...definition, trigger };
}
