"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  listNotifications,
  markAllRead,
  markRead,
  type NotificationOut,
} from "@/lib/api-client/notifications";
import { UNREAD_NOTIFICATIONS_QUERY_KEY } from "@/src/api/badges";
import {
  Badge,
  type BadgeTone,
  Button,
  EmptyState,
  ErrorState,
  FilterPills,
  PageHeader,
  Table,
} from "@/src/components/ui";

const STATUS_FILTERS = ["all", "unread", "read", "sent", "failed"] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number];

const STATUS_TONE: Record<string, BadgeTone> = {
  unread: "primary",
  read: "neutral",
  sent: "success",
  failed: "danger",
};

function linkFor(n: NotificationOut): string | null {
  const link = n.payload["link"];
  if (typeof link === "string") return link;
  if (n.run_id) return `/runs/${n.run_id}`;
  return null;
}

export default function NotificationsPage() {
  const queryClient = useQueryClient();
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [rows, setRows] = useState<NotificationOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    try {
      setError(null);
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
    await queryClient.invalidateQueries({ queryKey: UNREAD_NOTIFICATIONS_QUERY_KEY });
  }

  async function onMarkAllRead() {
    await markAllRead();
    await load();
    await queryClient.invalidateQueries({ queryKey: UNREAD_NOTIFICATIONS_QUERY_KEY });
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader
        title="Notifications"
        actions={
          <Button variant="secondary" onClick={onMarkAllRead}>
            Mark all read
          </Button>
        }
      />

      <FilterPills
        className="mb-4"
        value={filter}
        onChange={(key) => setFilter(key as StatusFilter)}
        options={STATUS_FILTERS.map((status) => ({
          key: status,
          label: status[0].toUpperCase() + status.slice(1),
        }))}
      />

      {error ? (
        <div className="mb-4">
          <ErrorState description={error} onRetry={load} />
        </div>
      ) : null}

      {rows !== null && rows.length === 0 ? (
        <EmptyState title="No notifications here" />
      ) : (
        <Table
          columns={[
            {
              key: "title",
              header: "Title",
              render: (n: NotificationOut) =>
                linkFor(n) ? (
                  <Link href={linkFor(n) as string} className="font-medium text-primary hover:underline">
                    {n.title}
                  </Link>
                ) : (
                  n.title
                ),
            },
            { key: "channel", header: "Channel", render: (n: NotificationOut) => n.channel_type },
            {
              key: "status",
              header: "Status",
              render: (n: NotificationOut) => (
                <Badge tone={STATUS_TONE[n.status] ?? "neutral"}>{n.status}</Badge>
              ),
            },
            {
              key: "when",
              header: "When",
              render: (n: NotificationOut) => new Date(n.created_at).toLocaleString(),
            },
            {
              key: "actions",
              header: "",
              render: (n: NotificationOut) =>
                n.status === "unread" ? (
                  <Button variant="ghost" size="sm" onClick={() => onMarkRead(n.id)}>
                    Mark read
                  </Button>
                ) : null,
            },
          ]}
          rows={rows ?? []}
          rowKey={(n) => n.id}
          isLoading={rows === null}
        />
      )}
    </main>
  );
}
