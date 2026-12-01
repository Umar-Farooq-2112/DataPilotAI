"use client";

import { useEffect, useState } from "react";

import {
  ApiError,
  SystemStatusOut,
  getSystemStatus,
} from "@/lib/api-client/costs";

function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return `${err.code}: ${err.message}`;
  return err instanceof Error ? err.message : "unknown error";
}

const REFRESH_INTERVAL_MS = 5000;

export default function SystemSettingsPage() {
  const [status, setStatus] = useState<SystemStatusOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    function load() {
      getSystemStatus()
        .then((data) => {
          if (!cancelled) setStatus(data);
        })
        .catch((err) => {
          if (!cancelled) setError(errorMessage(err));
        });
    }
    load();
    const interval = setInterval(load, REFRESH_INTERVAL_MS);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, []);

  return (
    <main className="mx-auto flex max-w-3xl flex-col gap-6 p-8 text-black dark:text-zinc-50">
      <h1 className="text-2xl font-semibold">Settings &rsaquo; System</h1>
      {error && <p className="text-sm text-red-600">{error}</p>}
      {status && (
        <>
          {status.grafana_url && (
            <a
              href={status.grafana_url}
              target="_blank"
              rel="noreferrer"
              className="w-fit rounded border border-zinc-400 px-3 py-1 text-sm underline dark:border-zinc-600"
            >
              Open Grafana
            </a>
          )}

          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded border border-zinc-300 p-3 dark:border-zinc-700">
              <div className="text-xs text-zinc-500">Queue depth</div>
              <div className="text-lg font-semibold">{status.queue_depth}</div>
            </div>
            <div className="rounded border border-zinc-300 p-3 dark:border-zinc-700">
              <div className="text-xs text-zinc-500">Oldest ready</div>
              <div className="text-lg font-semibold">
                {status.oldest_ready_age_seconds !== null
                  ? `${status.oldest_ready_age_seconds.toFixed(0)}s`
                  : "—"}
              </div>
            </div>
            <div className="rounded border border-zinc-300 p-3 dark:border-zinc-700">
              <div className="text-xs text-zinc-500">Practice copies</div>
              <div className="text-lg font-semibold">{status.practice_copies}</div>
            </div>
            <div className="rounded border border-zinc-300 p-3 dark:border-zinc-700">
              <div className="text-xs text-zinc-500">Pending approvals</div>
              <div className="text-lg font-semibold">{status.pending_approvals}</div>
            </div>
          </div>

          <div>
            <h2 className="mb-2 text-sm font-medium">Scheduler</h2>
            {status.scheduler ? (
              <p className="text-sm text-zinc-500">
                Leader: {status.scheduler.worker_id} · last tick{" "}
                {status.scheduler.last_tick}
              </p>
            ) : (
              <p className="text-sm text-red-600">No scheduler leader</p>
            )}
          </div>

          <div>
            <h2 className="mb-2 text-sm font-medium">Workers</h2>
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
                  <th className="py-2">Worker</th>
                  <th className="py-2">Started</th>
                  <th className="py-2 text-right">Concurrency</th>
                  <th className="py-2 text-right">Current steps</th>
                </tr>
              </thead>
              <tbody>
                {status.workers.map((w) => (
                  <tr
                    key={w.worker_id}
                    className="border-b border-zinc-200 dark:border-zinc-800"
                  >
                    <td className="py-2 font-mono text-xs">{w.worker_id}</td>
                    <td className="py-2">{w.started_at}</td>
                    <td className="py-2 text-right">{w.concurrency}</td>
                    <td className="py-2 text-right">{w.current_steps}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {status.workers.length === 0 && (
              <p className="mt-2 text-sm text-zinc-500">No active workers.</p>
            )}
          </div>
        </>
      )}
    </main>
  );
}
