"use client";

import { useEffect, useState } from "react";

import { listRuns, type RunOut } from "@/lib/api-client/runs";
import { Badge, Button, Spinner, type BadgeTone } from "@/src/components/ui";

export interface RunsDrawerProps {
  agentId: string;
  selectedRunId: string | null;
  onSelectRun: (runId: string | null) => void;
  onClose: () => void;
}

const RUN_STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  running: "primary",
  waiting_approval: "warning",
  cancelled: "neutral",
  queued: "neutral",
};

/** R14's debug/runs drawer: recent runs for this agent. Selecting one drives the canvas's
 * execution-status overlay (via the page's `getRun` fetch keyed off `selectedRunId`). */
export function RunsDrawer({ agentId, selectedRunId, onSelectRun, onClose }: RunsDrawerProps) {
  const [runs, setRuns] = useState<RunOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listRuns({ agent_id: agentId, limit: 20 })
      .then(setRuns)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [agentId]);

  return (
    <div
      className="absolute left-0 top-0 z-30 h-full w-80 shrink-0 overflow-y-auto border-r border-border bg-surface p-4 shadow-xl"
      data-testid="runs-drawer"
    >
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-foreground">Runs</h2>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>

      {error && <p className="text-sm text-danger">{error}</p>}
      {!error && runs === null && <Spinner label="Loading runs" />}
      {runs !== null && runs.length === 0 && (
        <p className="text-sm text-muted-foreground">No runs yet.</p>
      )}

      <ul className="flex flex-col gap-1.5">
        {(runs ?? []).map((r) => (
          <li key={r.id}>
            <button
              type="button"
              onClick={() => onSelectRun(selectedRunId === r.id ? null : r.id)}
              className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2 py-1.5 text-left text-xs transition-colors ${
                selectedRunId === r.id
                  ? "border-primary bg-primary/5"
                  : "border-border bg-surface hover:bg-surface-muted"
              }`}
              data-testid={`run-row-${r.id}`}
            >
              <span className="truncate font-mono">{r.id}</span>
              <Badge tone={RUN_STATUS_TONE[r.status] ?? "neutral"}>{r.status}</Badge>
            </button>
          </li>
        ))}
      </ul>

      {selectedRunId && (
        <p className="mt-3 text-xs text-muted-foreground">
          Node statuses from this run are overlaid on the canvas. Click a node to see its
          input/output.
        </p>
      )}
    </div>
  );
}
