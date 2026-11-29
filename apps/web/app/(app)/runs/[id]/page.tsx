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

function StepRow({ step }: { step: StepOut }) {
  const [expanded, setExpanded] = useState(false);
  const [input, setInput] = useState<PayloadOut | null>(null);
  const [output, setOutput] = useState<PayloadOut | null>(null);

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
        </span>
      </button>
      {step.error && <p className="mt-1 text-xs text-red-600">{step.error}</p>}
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

export default function RunDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const [detail, setDetail] = useState<RunDetailOut | null>(null);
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
        <StatusBadge status={run.status} />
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

      <h2 className="mt-6 text-sm font-medium">Timeline</h2>
      <ul className="mt-2 text-sm">
        {steps.map((step) => (
          <StepRow key={step.id} step={step} />
        ))}
      </ul>
      {steps.length === 0 && (
        <p className="mt-2 text-sm text-zinc-500">No steps yet.</p>
      )}
    </main>
  );
}
