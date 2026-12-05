"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";

import { Badge } from "@/src/components/ui";
import type { TableNodeData } from "@/src/lib/knowledge-map/toFlow";

/** A table card on the knowledge-map ER diagram (SPEC-016 R8): table name, column count, and its
 * inferred role, if known. Both handles are used since a relationship can enter or leave a table
 * either side (this isn't a directed workflow graph). */
export function TableNode({ data, selected }: NodeProps) {
  const { table, columnCount, role } = data as TableNodeData;
  return (
    <div
      className={`w-[220px] rounded-xl border bg-surface p-3 shadow-sm transition-shadow ${
        selected ? "border-primary shadow-md ring-2 ring-ring" : "border-border"
      }`}
      data-testid={`table-node-${table}`}
    >
      <Handle type="target" position={Position.Top} />
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-sm font-medium text-foreground">{table}</span>
        {role ? <Badge tone="neutral">{role}</Badge> : null}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {columnCount} column{columnCount === 1 ? "" : "s"}
      </p>
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}
