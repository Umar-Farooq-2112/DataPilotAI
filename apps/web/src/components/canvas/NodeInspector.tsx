"use client";

import type { NodeCatalogEntry } from "@/lib/api-client/nodes";
import { Button, FormField, Input, Select } from "@/src/components/ui";
import { buildFieldSpecs, type JsonSchema } from "@/src/lib/workflow/schemaForm";
import type { TriggerEntry, WorkflowNode } from "@/src/lib/workflow/types";

import { RawConfigFallback, SchemaForm } from "./SchemaForm";

export type InspectorSelection =
  | { kind: "node"; node: WorkflowNode }
  | { kind: "trigger"; trigger: TriggerEntry };

export interface NodeInspectorProps {
  selection: InspectorSelection;
  catalog: NodeCatalogEntry[];
  onChangeNodeConfig: (nodeId: string, config: Record<string, unknown>) => void;
  onChangeNodeLabel: (nodeId: string, label: string) => void;
  onDeleteNode: (nodeId: string) => void;
  onChangeTrigger: (trigger: TriggerEntry) => void;
  onClose: () => void;
}

const TRIGGER_TYPES: TriggerEntry["type"][] = ["schedule", "manual"];

/** The side panel opened by selecting a node or the fixed trigger card (R5, R7): a form built
 * from that node type's config JSON Schema, falling back to raw JSON for shapes the minimal
 * renderer can't represent. */
export function NodeInspector({
  selection,
  catalog,
  onChangeNodeConfig,
  onChangeNodeLabel,
  onDeleteNode,
  onChangeTrigger,
  onClose,
}: NodeInspectorProps) {
  const typeName = selection.kind === "node" ? selection.node.type : selection.trigger.type;
  const entry = catalog.find((e) => e.type === typeName);
  const schema = entry?.config_schema as JsonSchema | undefined;
  const config =
    (selection.kind === "node" ? selection.node.config : selection.trigger.config) ?? {};
  const canRenderForm = schema ? buildFieldSpecs(schema) !== null : false;

  function handleConfigChange(next: Record<string, unknown>) {
    if (selection.kind === "node") {
      onChangeNodeConfig(selection.node.id, next);
    } else {
      onChangeTrigger({ ...selection.trigger, config: next });
    }
  }

  return (
    <div
      className="absolute right-0 top-0 z-20 h-full w-80 shrink-0 overflow-y-auto border-l border-border bg-surface p-4 shadow-xl"
      data-testid="node-inspector"
    >
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-foreground">
          {selection.kind === "trigger" ? "Trigger" : selection.node.label ?? selection.node.type}
        </h2>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>

      {selection.kind === "node" && (
        <div className="mb-4 flex flex-col gap-3">
          <FormField label="Label">
            <Input
              value={selection.node.label ?? ""}
              onChange={(e) => onChangeNodeLabel(selection.node.id, e.target.value)}
              placeholder={selection.node.type}
            />
          </FormField>
          <p className="text-xs text-muted-foreground">
            Type: <span className="font-mono">{selection.node.type}</span> · Id:{" "}
            <span className="font-mono">{selection.node.id}</span>
          </p>
        </div>
      )}

      {selection.kind === "trigger" && (
        <div className="mb-4">
          <FormField label="Trigger type">
            <Select
              value={selection.trigger.type}
              onChange={(e) =>
                onChangeTrigger({
                  type: e.target.value as TriggerEntry["type"],
                  config: {},
                })
              }
            >
              {TRIGGER_TYPES.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </Select>
          </FormField>
        </div>
      )}

      {schema ? (
        canRenderForm ? (
          <SchemaForm schema={schema} value={config} onChange={handleConfigChange} />
        ) : (
          <RawConfigFallback value={config} onChange={handleConfigChange} />
        )
      ) : (
        <p className="text-xs text-muted-foreground">Unknown node type: no schema available.</p>
      )}

      {selection.kind === "node" && (
        <Button
          variant="danger"
          size="sm"
          className="mt-4"
          onClick={() => onDeleteNode(selection.node.id)}
        >
          Delete node
        </Button>
      )}
    </div>
  );
}
