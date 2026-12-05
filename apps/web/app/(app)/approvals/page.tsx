"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ApprovalOut, listApprovals } from "@/lib/api-client/approvals";
import {
  Badge,
  type BadgeTone,
  EmptyState,
  ErrorState,
  FilterPills,
  PageHeader,
  Table,
} from "@/src/components/ui";

const DECIDED_STATUSES = ["approved", "rejected", "expired"];

const STATUS_TONE: Record<string, BadgeTone> = {
  pending: "warning",
  approved: "success",
  rejected: "danger",
  expired: "neutral",
};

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
        if (!cancelled) {
          setApprovals(rows);
          setError(null);
        }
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
      <PageHeader title="Approvals" />

      <FilterPills
        className="mb-4"
        value={tab}
        onChange={(key) => setTab(key as "pending" | "decided")}
        options={[
          { key: "pending", label: "Pending" },
          { key: "decided", label: "Decided" },
        ]}
      />

      {error ? (
        <div className="mb-4">
          <ErrorState description={error} />
        </div>
      ) : null}

      {approvals !== null && approvals.length === 0 ? (
        <EmptyState title="No approvals here" />
      ) : (
        <Table
          columns={[
            {
              key: "run",
              header: "Run",
              render: (a: ApprovalOut) => (
                <Link href={`/approvals/${a.id}`} className="font-medium text-primary hover:underline">
                  {a.run_id}
                </Link>
              ),
            },
            {
              key: "table",
              header: "Table",
              render: (a: ApprovalOut) => (a.action as DbWriteAction).table ?? "—",
            },
            {
              key: "rows_affected",
              header: "Rows affected",
              render: (a: ApprovalOut) => (a.preview as WritePreview).affected_count ?? "—",
            },
            {
              key: "status",
              header: "Status",
              render: (a: ApprovalOut) => (
                <Badge tone={STATUS_TONE[a.status] ?? "neutral"}>{a.status}</Badge>
              ),
            },
            {
              key: "time_left",
              header: "Time left",
              render: (a: ApprovalOut) => (a.status === "pending" ? timeLeft(a.expires_at) : "—"),
            },
          ]}
          rows={approvals ?? []}
          rowKey={(a) => a.id}
          isLoading={approvals === null}
        />
      )}
    </main>
  );
}
