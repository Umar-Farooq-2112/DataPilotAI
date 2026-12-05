"use client";

import { Handle, Position, type NodeProps } from "@xyflow/react";

import { Badge, type BadgeTone } from "@/src/components/ui";
import { cn } from "@/src/lib/cn";
import type { WorkflowNodeData } from "@/src/lib/workflow/toFlow";

/** R14: maps a `StepOut.status` value (`pending`/`running`/`succeeded`/`failed`/
 * `waiting_approval`/`skipped` — confirmed against `core/engine/runner.py` and `service.py`, there
 * is no `cancelled` step status, only run status) to a ring/badge tone for the execution overlay. */
const EXEC_STATUS_RING: Record<string, string> = {
  succeeded: "ring-2 ring-success border-success",
  failed: "ring-2 ring-danger border-danger",
  running: "ring-2 ring-primary border-primary animate-pulse",
  waiting_approval: "ring-2 ring-warning border-warning",
  pending: "ring-1 ring-border",
  skipped: "ring-1 ring-border opacity-60",
};

const EXEC_STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  running: "primary",
  waiting_approval: "warning",
  pending: "neutral",
  skipped: "neutral",
};

/** A canvas node card (SPEC-016 R3): label/type plus a one-line config summary that reuses the
 * same text the "steps" tab already shows, so the two views never disagree. Trigger nodes (R7)
 * render distinctly and have no input handle. `execStatus` (R14) overlays a selected run's step
 * status as a colored ring and badge. */
export function WorkflowNodeCard({ data, selected }: NodeProps) {
  const { isTrigger, label, typeName, summary, errored, execStatus } = data as WorkflowNodeData;
  return (
    <div
      className={cn(
        "w-[220px] rounded-xl border bg-surface p-3 shadow-sm transition-shadow",
        isTrigger ? "border-primary/50 bg-primary/5" : "border-border",
        selected && "shadow-md ring-2 ring-ring",
        errored && "border-danger ring-2 ring-danger",
        !errored && execStatus && EXEC_STATUS_RING[execStatus],
        execStatus && "cursor-pointer",
      )}
      data-testid={`workflow-node-${isTrigger ? "trigger" : typeName}`}
    >
      {!isTrigger && <Handle type="target" position={Position.Top} />}
      <div className="flex items-center justify-between gap-2">
        <span className="truncate text-sm font-medium text-foreground">{label}</span>
        {isTrigger ? (
          <Badge tone="primary">trigger</Badge>
        ) : (
          <Badge tone="neutral">{typeName}</Badge>
        )}
      </div>
      <p className="mt-1 truncate font-mono text-xs text-muted-foreground">{summary}</p>
      {execStatus && (
        <Badge tone={EXEC_STATUS_TONE[execStatus] ?? "neutral"} className="mt-2">
          {execStatus}
        </Badge>
      )}
      <Handle type="source" position={Position.Bottom} />
    </div>
  );
}
