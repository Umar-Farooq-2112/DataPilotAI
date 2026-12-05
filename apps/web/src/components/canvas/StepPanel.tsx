"use client";

import { useEffect, useState } from "react";

import { ApiError, getStepPayload, type StepOut } from "@/lib/api-client/runs";
import { Badge, Button, JsonViewer, Spinner, type BadgeTone } from "@/src/components/ui";

export interface StepPanelProps {
  step: StepOut;
  onClose: () => void;
}

const STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  running: "primary",
  waiting_approval: "warning",
  pending: "neutral",
  skipped: "neutral",
};

/** R14: "clicking a node while a run is selected shows that step's real input/output" — fetches
 * both payload kinds via `GET /v1/steps/{step_id}/payload/{kind}` (there is no `logs` field on
 * `Step`, only `input`/`output`/`error`, per the spec's flagged clarification). */
export function StepPanel({ step, onClose }: StepPanelProps) {
  // Rendered keyed by `step.id` (see the canvas page), so a different step remounts this
  // component rather than reusing state — these initial values are each fresh step's starting
  // point, with no need to reset them from inside the effect below.
  const [input, setInput] = useState<unknown>(undefined);
  const [output, setOutput] = useState<unknown>(undefined);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    const fetches: Promise<void>[] = [];
    if (step.has_input) {
      fetches.push(
        getStepPayload(step.id, "input").then((p) => {
          if (!cancelled) setInput(p.payload);
        }),
      );
    }
    if (step.has_output) {
      fetches.push(
        getStepPayload(step.id, "output").then((p) => {
          if (!cancelled) setOutput(p.payload);
        }),
      );
    }

    Promise.all(fetches)
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [step.id, step.has_input, step.has_output]);

  return (
    <div
      className="absolute right-0 top-0 z-30 h-full w-96 shrink-0 overflow-y-auto border-l border-border bg-surface p-4 shadow-xl"
      data-testid="step-panel"
    >
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-foreground">
          {step.node_id} <span className="font-mono text-xs text-muted-foreground">({step.node_type})</span>
        </h2>
        <Button variant="ghost" size="sm" onClick={onClose}>
          Close
        </Button>
      </div>

      <Badge tone={STATUS_TONE[step.status] ?? "neutral"} className="mb-3">
        {step.status}
      </Badge>

      {step.error && (
        <div className="mb-4 rounded-lg border border-danger/40 bg-danger/10 p-2 text-xs text-danger">
          {step.error}
        </div>
      )}

      {loading && <Spinner label="Loading step payload" />}
      {error && <p className="text-sm text-danger">{error}</p>}

      {!loading && !error && (
        <div className="flex flex-col gap-4">
          <div>
            <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Input
            </h3>
            {step.has_input ? (
              <JsonViewer data={input} />
            ) : (
              <p className="text-xs text-muted-foreground">No input payload recorded.</p>
            )}
          </div>
          <div>
            <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Output
            </h3>
            {step.has_output ? (
              <JsonViewer data={output} />
            ) : (
              <p className="text-xs text-muted-foreground">No output payload recorded.</p>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
