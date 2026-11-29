"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { listRuns, ListRunsFilters, RunOut } from "@/lib/api-client/runs";

function StatusBadge({ status }: { status: string }) {
  const color =
    status === "succeeded"
      ? "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200"
      : status === "failed"
        ? "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200"
        : status === "cancelled"
          ? "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
          : "bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-200";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${color}`}>
      {status}
    </span>
  );
}

export default function RunsPage() {
  const [runs, setRuns] = useState<RunOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<ListRunsFilters>({});

  useEffect(() => {
    listRuns(filters)
      .then(setRuns)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load runs"),
      );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.status, filters.mode, filters.kind]);

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="mb-6 text-2xl font-semibold">Runs</h1>

      <div className="mb-4 flex gap-2 text-sm">
        <select
          className="input"
          value={filters.status ?? ""}
          onChange={(e) =>
            setFilters({ ...filters, status: e.target.value || undefined })
          }
        >
          <option value="">Any status</option>
          {[
            "queued",
            "running",
            "waiting_approval",
            "succeeded",
            "failed",
            "cancelled",
          ].map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        <select
          className="input"
          value={filters.mode ?? ""}
          onChange={(e) =>
            setFilters({ ...filters, mode: e.target.value || undefined })
          }
        >
          <option value="">Any mode</option>
          <option value="live">live</option>
          <option value="practice">practice</option>
        </select>
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
            <th className="py-2">Run</th>
            <th className="py-2">Kind</th>
            <th className="py-2">Mode</th>
            <th className="py-2">Status</th>
            <th className="py-2">Started</th>
            <th className="py-2">Cost</th>
          </tr>
        </thead>
        <tbody>
          {(runs ?? []).map((r) => (
            <tr
              key={r.id}
              className="border-b border-zinc-200 dark:border-zinc-800"
            >
              <td className="py-2">
                <Link href={`/runs/${r.id}`} className="underline">
                  {r.id}
                </Link>
              </td>
              <td className="py-2">{r.kind}</td>
              <td className="py-2">{r.mode}</td>
              <td className="py-2">
                <StatusBadge status={r.status} />
              </td>
              <td className="py-2">{r.started_at ?? "—"}</td>
              <td className="py-2">${r.cost_usd.toFixed(4)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {runs !== null && runs.length === 0 && (
        <p className="mt-4 text-sm text-zinc-500">No runs yet.</p>
      )}
    </main>
  );
}
