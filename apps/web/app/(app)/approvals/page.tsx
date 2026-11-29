"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApprovalOut, listApprovals } from "@/lib/api-client/approvals";

const DECIDED_STATUSES = ["approved", "rejected", "expired"];

interface DbWriteAction {
  table?: string;
}

interface WritePreview {
  affected_count?: number;
}

function timeLeft(expiresAt: string): string {
  const ms = new Date(expiresAt).getTime() - Date.now();
  if (ms <= 0) return "overdue";
  const hours = Math.round(ms / (1000 * 60 * 60));
  if (hours < 24) return `${hours}h left`;
  return `${Math.round(hours / 24)}d left`;
}

export default function ApprovalsPage() {
  const [tab, setTab] = useState<"pending" | "decided">("pending");
  const [approvals, setApprovals] = useState<ApprovalOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const rows =
          tab === "pending"
            ? await listApprovals({ status: "pending", limit: 200 })
            : (
                await Promise.all(
                  DECIDED_STATUSES.map((status) =>
                    listApprovals({ status, limit: 200 }),
                  ),
                )
              ).flat();
        if (!cancelled) setApprovals(rows);
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error ? err.message : "failed to load approvals",
          );
        }
      }
    }
    load();
    const interval = setInterval(load, 15_000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [tab]);

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="mb-6 text-2xl font-semibold">Approvals</h1>

      <div className="mb-4 flex gap-2 text-sm">
        <button
          className={`rounded px-3 py-1 ${tab === "pending" ? "bg-zinc-800 text-white dark:bg-zinc-200 dark:text-zinc-900" : "border border-zinc-300 dark:border-zinc-700"}`}
          onClick={() => setTab("pending")}
        >
          Pending
        </button>
        <button
          className={`rounded px-3 py-1 ${tab === "decided" ? "bg-zinc-800 text-white dark:bg-zinc-200 dark:text-zinc-900" : "border border-zinc-300 dark:border-zinc-700"}`}
          onClick={() => setTab("decided")}
        >
          Decided
        </button>
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
            <th className="py-2">Run</th>
            <th className="py-2">Table</th>
            <th className="py-2">Rows affected</th>
            <th className="py-2">Status</th>
            <th className="py-2">Time left</th>
          </tr>
        </thead>
        <tbody>
          {(approvals ?? []).map((a) => (
            <tr
              key={a.id}
              className="border-b border-zinc-200 dark:border-zinc-800"
            >
              <td className="py-2">
                <Link href={`/approvals/${a.id}`} className="underline">
                  {a.run_id}
                </Link>
              </td>
              <td className="py-2">
                {(a.action as DbWriteAction).table ?? "—"}
              </td>
              <td className="py-2">
                {(a.preview as WritePreview).affected_count ?? "—"}
              </td>
              <td className="py-2">{a.status}</td>
              <td className="py-2">
                {a.status === "pending" ? timeLeft(a.expires_at) : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {approvals !== null && approvals.length === 0 && (
        <p className="mt-4 text-sm text-zinc-500">No approvals here.</p>
      )}
    </main>
  );
}
