/** The wire shapes from docs/workflow/workflow.schema.json (NodeEntry, EdgeEntry, TriggerEntry).
 * No new fields here — this is purely a typed view of the same `definition` object the JSON
 * editor already reads/writes (SPEC-016 R1, R6). */

export interface WorkflowNode {
  id: string;
  type: string;
  version?: number;
  label?: string | null;
  config?: Record<string, unknown>;
}

export interface WorkflowEdge {
  from: string;
  to: string;
  when?: string | null;
}

export interface TriggerEntry {
  type: "schedule" | "manual";
  config?: Record<string, unknown>;
}

export interface WorkflowDefinition {
  schema_version: number;
  name: string;
  description?: string | null;
  trigger: TriggerEntry;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  budget?: unknown;
  [key: string]: unknown;
}

/** The canvas synthesizes a visual-only node id for the fixed trigger card (R7); it is never
 * written into `definition` and is rejected as a real node id by the schema's id pattern. */
export const TRIGGER_NODE_ID = "__trigger__";
