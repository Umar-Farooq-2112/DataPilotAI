"use client";

import { useState } from "react";

import {
  BaseEdge,
  EdgeLabelRenderer,
  getBezierPath,
  type EdgeProps,
} from "@xyflow/react";

import { Input } from "@/src/components/ui";
import type { WorkflowEdgeData } from "@/src/lib/workflow/toFlow";

export interface WorkflowEdgeLineData extends WorkflowEdgeData {
  onWhenChange?: (when: string | null) => void;
  /** R14: a visible (not keyboard-only) delete affordance per edge. Absent for the synthesized
   * trigger->start edge, which isn't a real `EdgeEntry` and can't be deleted this way. */
  onDelete?: () => void;
}

export interface WorkflowEdgeLineProps extends EdgeProps {
  data?: WorkflowEdgeLineData;
}

export interface EdgeWhenLabelProps {
  when: string | null;
  onWhenChange?: (when: string | null) => void;
  /** R14: a visible (not keyboard-only) delete affordance; absent for the synthesized
   * trigger->start edge, which isn't a real `EdgeEntry` and can't be deleted this way. */
  onDelete?: () => void;
}

/** The edge's label content (R4's discoverable "+ when" affordance, R14's visible delete button):
 * pulled out of `WorkflowEdgeLine` so it can be unit-tested without a full React Flow/portal
 * render (`EdgeLabelRenderer` requires the real `<ReactFlow>` tree to portal into). */
export function EdgeWhenLabel({ when, onWhenChange, onDelete }: EdgeWhenLabelProps) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(when ?? "");

  function commit() {
    setEditing(false);
    onWhenChange?.(draft.trim() ? draft.trim() : null);
  }

  if (editing) {
    return (
      <Input
        autoFocus
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === "Enter") commit();
          if (e.key === "Escape") setEditing(false);
        }}
        className="h-7 w-32 text-xs"
        placeholder="when expr"
      />
    );
  }

  return (
    <div className="flex items-center gap-1">
      <button
        type="button"
        onClick={() => setEditing(true)}
        className="rounded border border-border bg-surface px-1.5 py-0.5 text-[10px] text-muted-foreground shadow-sm hover:text-foreground"
        title="Edit this edge's when condition"
      >
        {when ?? "+ when"}
      </button>
      {onDelete && (
        <button
          type="button"
          onClick={onDelete}
          aria-label="Delete edge"
          title="Delete edge"
          className="rounded-full border border-border bg-surface px-1.5 py-0.5 text-[10px] font-semibold text-danger shadow-sm hover:bg-danger/10"
        >
          ✕
        </button>
      )}
    </div>
  );
}

/** An edge with an optional `when` expression label (R4), click-to-edit inline. */
export function WorkflowEdgeLine({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  data,
  markerEnd,
  selected,
}: WorkflowEdgeLineProps) {
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    targetX,
    targetY,
    sourcePosition,
    targetPosition,
  });

  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd} style={selected ? { strokeWidth: 2 } : undefined} />
      <EdgeLabelRenderer>
        <div
          style={{
            position: "absolute",
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
            pointerEvents: "all",
          }}
          className="nodrag nopan"
        >
          <EdgeWhenLabel when={data?.when ?? null} onWhenChange={data?.onWhenChange} onDelete={data?.onDelete} />
        </div>
      </EdgeLabelRenderer>
    </>
  );
}
