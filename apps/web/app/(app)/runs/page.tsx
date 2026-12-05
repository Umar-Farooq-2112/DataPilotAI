"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { listRuns, ListRunsFilters, RunOut } from "@/lib/api-client/runs";
import {
  Badge,
  type BadgeTone,
  EmptyState,
  ErrorState,
  PageHeader,
  Select,
  Table,
} from "@/src/components/ui";

const STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  cancelled: "neutral",
  queued: "primary",
  running: "primary",
  waiting_approval: "warning",
};

export default function RunsPage() {
  const [runs, setRuns] = useState<RunOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<ListRunsFilters>({});

  function load() {
    setError(null);
    return listRuns(filters)
      .then(setRuns)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load runs"),
      );
  }

  useEffect(() => {
    // load() awaits before calling setRuns/setError, so this is a normal fetch-on-mount/
    // filter-change, not a synchronous cascading render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filters.status, filters.mode, filters.kind]);

  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader title="Runs" />

      <div className="mb-4 flex gap-2">
        <Select
          className="w-auto"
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
        </Select>
        <Select
          className="w-auto"
          value={filters.mode ?? ""}
          onChange={(e) =>
            setFilters({ ...filters, mode: e.target.value || undefined })
          }
        >
          <option value="">Any mode</option>
          <option value="live">live</option>
          <option value="practice">practice</option>
        </Select>
      </div>

      {error ? (
        <div className="mb-4">
          <ErrorState description={error} onRetry={load} />
        </div>
      ) : null}

      {runs !== null && runs.length === 0 ? (
        <EmptyState title="No runs yet" />
      ) : (
        <Table
          columns={[
            {
              key: "id",
              header: "Run",
              render: (r: RunOut) => (
                <Link href={`/runs/${r.id}`} className="font-medium text-primary hover:underline">
                  {r.id}
                </Link>
              ),
            },
            { key: "kind", header: "Kind", render: (r: RunOut) => r.kind },
            { key: "mode", header: "Mode", render: (r: RunOut) => r.mode },
            {
              key: "status",
              header: "Status",
              render: (r: RunOut) => <Badge tone={STATUS_TONE[r.status] ?? "neutral"}>{r.status}</Badge>,
            },
            { key: "started_at", header: "Started", render: (r: RunOut) => r.started_at ?? "—" },
            { key: "cost", header: "Cost", render: (r: RunOut) => `$${r.cost_usd.toFixed(4)}` },
          ]}
          rows={runs ?? []}
          rowKey={(r) => r.id}
          isLoading={runs === null}
        />
      )}
    </main>
  );
}
