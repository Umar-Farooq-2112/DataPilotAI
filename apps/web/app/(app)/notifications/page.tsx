"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import {
  listNotifications,
  markAllRead,
  markRead,
  type NotificationOut,
} from "@/lib/api-client/notifications";

const STATUS_FILTERS = ["all", "unread", "read", "sent", "failed"] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number];

function linkFor(n: NotificationOut): string | null {
  const link = n.payload["link"];
  if (typeof link === "string") return link;
  if (n.run_id) return `/runs/${n.run_id}`;
  return null;
}

export default function NotificationsPage() {
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [rows, setRows] = useState<NotificationOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      const data = await listNotifications(
        filter === "all" ? { limit: 200 } : { status: filter, limit: 200 },
      );
      setRows(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to load notifications");
    }
  }

  useEffect(() => {
    let cancelled = false;
    // load() awaits before calling setRows/setError, so this is a normal fetch-on-mount/
    // filter-change, not a synchronous cascading render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load().catch(() => {
      // handled inside load()
    });
    const interval = setInterval(() => {
      if (!cancelled) load();
    }, 15_000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter]);

  async function onMarkRead(id: string) {
    await markRead(id);
    await load();
  }

  async function onMarkAllRead() {
    await markAllRead();
    await load();
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Notifications</h1>
        <button
          type="button"
          onClick={onMarkAllRead}
          className="rounded px-3 py-1 text-sm border border-zinc-300 dark:border-zinc-700"
        >
          Mark all read
        </button>
      </div>

      <div className="mb-4 flex gap-2 text-sm">
        {STATUS_FILTERS.map((status) => (
          <button
            key={status}
            className={`rounded px-3 py-1 ${filter === status ? "bg-zinc-800 text-white dark:bg-zinc-200 dark:text-zinc-900" : "border border-zinc-300 dark:border-zinc-700"}`}
            onClick={() => setFilter(status)}
          >
            {status}
          </button>
        ))}
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
            <th className="py-2">Title</th>
            <th className="py-2">Channel</th>
            <th className="py-2">Status</th>
            <th className="py-2">When</th>
            <th className="py-2"></th>
          </tr>
        </thead>
        <tbody>
          {(rows ?? []).map((n) => (
            <tr key={n.id} className="border-b border-zinc-200 dark:border-zinc-800">
              <td className="py-2">
                {linkFor(n) ? (
                  <Link href={linkFor(n) as string} className="underline">
                    {n.title}
                  </Link>
                ) : (
                  n.title
                )}
              </td>
              <td className="py-2">{n.channel_type}</td>
              <td className="py-2">{n.status}</td>
              <td className="py-2">{new Date(n.created_at).toLocaleString()}</td>
              <td className="py-2">
                {n.status === "unread" && (
                  <button
                    type="button"
                    onClick={() => onMarkRead(n.id)}
                    className="underline"
                  >
                    Mark read
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows !== null && rows.length === 0 && (
        <p className="mt-4 text-sm text-zinc-500">No notifications here.</p>
      )}
    </main>
  );
}
