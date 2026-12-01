"use client";

import { use, useCallback, useEffect, useState } from "react";
import {
  ApiError,
  PayloadOut,
  RunDetailOut,
  StepOut,
  cancelRun,
  getRun,
  getStepPayload,
} from "@/lib/api-client/runs";
import { UndoResultOut, undoStep } from "@/lib/api-client/undo";
import { RunCostOut, getRunCost } from "@/lib/api-client/costs";
import { ConfirmDialog } from "@/src/components/ui/ConfirmDialog";
import { Tabs } from "@/src/components/ui/Tabs";

const ACTIVE_STATUSES = new Set(["queued", "running", "waiting_approval"]);
const REFRESH_INTERVAL_MS = 2000;

function StatusBadge({ status }: { status: string }) {
  const color =
    status === "succeeded"
      ? "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200"
      : status === "failed"
        ? "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200"
        : status === "cancelled" || status === "skipped"
          ? "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
          : "bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${color}`}>
      {status}
    </span>
  );
}

function StepRow({ step, onUndone }: { step: StepOut; onUndone: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState<PayloadOut | null>(null);
  const [output, setOutput] = useState<PayloadOut | null>(null);
  const [confirmingUndo, setConfirmingUndo] = useState(false);
  const [undoResult, setUndoResult] = useState<UndoResultOut | null>(null);
  const [undoError, setUndoError] = useState<string | null>(null);

  const canUndo = step.node_type === "db_write" && (step.undo?.none ?? 0) > 0;

  async function handleUndo() {
    setConfirmingUndo(false);
    setUndoError(null);
    try {
      const result = await undoStep(step.id);
      setUndoResult(result);
      onUndone();
    } catch (err) {
      setUndoError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  async function toggle() {
    const next = !expanded;
    setExpanded(next);
    if (next) {
      if (step.has_input && !input) {
        setInput(await getStepPayload(step.id, "input"));
      }
      if (step.has_output && !output) {
        setOutput(await getStepPayload(step.id, "output"));
      }
    }
  }

  return (
    <li className="border-b border-zinc-200 py-2 dark:border-zinc-800">
      <button
        className="flex w-full items-center justify-between text-left"
        onClick={toggle}
      >
        <span>
          <span className="font-mono text-xs text-zinc-500">
            {step.item_index !== null ? `[${step.item_index}] ` : ""}
          </span>
          {step.node_id}{" "}
          <span className="text-zinc-500">({step.node_type})</span>
        </span>
        <span className="flex items-center gap-2">
          <StatusBadge status={step.status} />
          <span className="text-xs text-zinc-500">
            ${step.cost_usd.toFixed(4)}
          </span>
          {step.node_type === "db_write" && (
            <button
              className="rounded border border-zinc-400 px-2 py-0.5 text-xs disabled:opacity-40 dark:border-zinc-600"
              disabled={!canUndo}
              onClick={(e) => {
                e.stopPropagation();
                setConfirmingUndo(true);
              }}
            >
              Undo
            </button>
          )}
        </span>
      </button>
      {step.error && <p className="mt-1 text-xs text-red-600">{step.error}</p>}
      {undoError && <p className="mt-1 text-xs text-red-600">{undoError}</p>}
      {undoResult && (
        <p className="mt-1 text-xs text-zinc-500">
          Undo: {undoResult.undone} undone
          {undoResult.conflicts.length > 0 &&
            `, ${undoResult.conflicts.length} conflict(s): ${undoResult.conflicts
              .map((c) => JSON.stringify(c.primary_key))
              .join(", ")}`}
        </p>
      )}
      <ConfirmDialog
        open={confirmingUndo}
        title="Undo this write?"
        description={`This will revert ${step.undo?.none ?? 0} row(s) back to their values before this step, unless they have changed since.`}
        confirmLabel="Undo"
        destructive
        onConfirm={handleUndo}
        onCancel={() => setConfirmingUndo(false)}
      />
      {expanded && (
        <div className="mt-2 space-y-2 text-xs">
          {input && (
            <div>
              <div className="font-medium">Input</div>
              <pre className="overflow-auto rounded bg-zinc-100 p-2 dark:bg-zinc-900">
                {JSON.stringify(input.payload, null, 2)}
              </pre>
            </div>
          )}
          {output && (
            <div>
              <div className="font-medium">Output</div>
              <pre className="overflow-auto rounded bg-zinc-100 p-2 dark:bg-zinc-900">
                {JSON.stringify(output.payload, null, 2)}
              </pre>
            </div>
          )}
          {step.attempts.length > 0 && (
            <div>
              <div className="font-medium">Attempts</div>
              <ul>
                {step.attempts.map((a) => (
                  <li key={a.attempt}>
                    #{a.attempt} — {a.outcome ?? "in progress"}
                    {a.error ? ` — ${JSON.stringify(a.error)}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </li>
  );
}

function CostTab({ cost }: { cost: RunCostOut | null }) {
  if (!cost) return <p className="text-sm text-zinc-500">Loading cost…</p>;
  if (cost.steps.length === 0) {
    return <p className="text-sm text-zinc-500">No model calls recorded for this run.</p>;
  }
  return (
    <div className="space-y-4 text-sm">
      {cost.steps.map((step) => (
        <div key={step.step_id} className="rounded border border-zinc-200 p-3 dark:border-zinc-800">
          <div className="flex justify-between font-medium">
            <span>
              {step.step_id} {step.node_type ? `(${step.node_type})` : ""}
            </span>
            <span>${step.usd.toFixed(4)}</span>
          </div>
          <table className="mt-2 w-full text-xs">
            <thead>
              <tr className="text-left text-zinc-500">
                <th className="py-1">Provider</th>
                <th className="py-1">Model</th>
                <th className="py-1 text-right">Tokens in</th>
                <th className="py-1 text-right">Tokens out</th>
                <th className="py-1 text-right">Latency</th>
                <th className="py-1 text-right">USD</th>
                <th className="py-1">Status</th>
              </tr>
            </thead>
            <tbody>
              {step.calls.map((call, i) => (
                <tr key={i} className="border-t border-zinc-100 dark:border-zinc-900">
                  <td className="py-1">{call.provider}</td>
                  <td className="py-1">{call.model}</td>
                  <td className="py-1 text-right">{call.tokens_in}</td>
                  <td className="py-1 text-right">{call.tokens_out}</td>
                  <td className="py-1 text-right">{call.latency_ms ?? "—"}ms</td>
                  <td className="py-1 text-right">${call.usd.toFixed(4)}</td>
                  <td className="py-1">{call.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

export default function RunDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const [detail, setDetail] = useState<RunDetailOut | null>(null);
  const [cost, setCost] = useState<RunCostOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setDetail(await getRun(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to load run");
    }
  }, [id]);

  useEffect(() => {
    getRun(id)
      .then(setDetail)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load run"),
      );
    getRunCost(id)
      .then(setCost)
      .catch(() => undefined);
  }, [id]);

  useEffect(() => {
    if (!detail || !ACTIVE_STATUSES.has(detail.run.status)) return;
    const interval = setInterval(refresh, REFRESH_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [detail, refresh]);

  async function handleCancel() {
    setError(null);
    try {
      await cancelRun(id);
      await refresh();
    } catch (err) {
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  if (!detail) {
    return <main className="mx-auto max-w-4xl p-8">Loading…</main>;
  }

  const { run, steps, total_cost_usd } = detail;

  return (
    <main className="mx-auto max-w-4xl p-8">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-semibold">{run.id}</h1>
        <span className="flex items-center gap-2">
          {run.over_budget && (
            <span
              className="rounded bg-red-100 px-2 py-0.5 text-xs font-medium text-red-800 dark:bg-red-900 dark:text-red-200"
              title="This run exceeded its workflow's budget.max_usd_per_run (advisory only)"
            >
              over budget
            </span>
          )}
          <StatusBadge status={run.status} />
        </span>
      </div>
      <p className="mt-1 text-sm text-zinc-500">
        {run.kind} · {run.mode} · {run.trigger_type} · started{" "}
        {run.started_at ?? "—"} · total cost ${total_cost_usd.toFixed(4)}
      </p>
      {run.error && (
        <p className="mt-2 text-sm text-red-600">
          {run.error_code}: {run.error}
        </p>
      )}

      {error && <p className="mt-2 text-sm text-red-600">{error}</p>}

      {ACTIVE_STATUSES.has(run.status) && (
        <button
          className="mt-4 rounded border border-red-400 px-4 py-2 text-sm text-red-700 dark:text-red-400"
          onClick={handleCancel}
        >
          Cancel run
        </button>
      )}

      <Tabs
        className="mt-6"
        items={[
          {
            value: "timeline",
            label: "Timeline",
            content: (
              <>
                <ul className="text-sm">
                  {steps.map((step) => (
                    <StepRow key={step.id} step={step} onUndone={refresh} />
                  ))}
                </ul>
                {steps.length === 0 && (
                  <p className="mt-2 text-sm text-zinc-500">No steps yet.</p>
                )}
              </>
            ),
          },
          {
            value: "cost",
            label: "Cost",
            content: <CostTab cost={cost} />,
          },
        ]}
      />
    </main>
  );
}
