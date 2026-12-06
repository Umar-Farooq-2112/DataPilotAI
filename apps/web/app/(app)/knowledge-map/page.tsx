"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { listConnections } from "@/lib/api-client/connections";
import {
  ApiError,
  analyzeConnection,
  getKnowledgeMapSummary,
  listAllKnowledgeItems,
} from "@/lib/api-client/knowledge-map";
import { KnowledgeMapView } from "@/src/components/knowledge-map/KnowledgeMapView";
import {
  Button,
  EmptyState,
  ErrorState,
  PageHeader,
  Select,
  Skeleton,
} from "@/src/components/ui";

const ANALYSIS_IN_PROGRESS = new Set(["queued", "running"]);

export default function KnowledgeMapPage() {
  const queryClient = useQueryClient();
  const [connectionId, setConnectionId] = useState<string | null>(null);

  const connectionsQuery = useQuery({
    queryKey: ["connections"],
    queryFn: listConnections,
  });

  const connections = connectionsQuery.data ?? [];
  const activeConnectionId = connectionId ?? connections[0]?.id ?? null;

  const summaryQuery = useQuery({
    queryKey: ["knowledge-map", "summary", activeConnectionId],
    queryFn: () => getKnowledgeMapSummary(activeConnectionId!),
    enabled: activeConnectionId !== null,
    refetchInterval: (query) =>
      query.state.data?.last_run_status &&
      ANALYSIS_IN_PROGRESS.has(query.state.data.last_run_status)
        ? 3_000
        : false,
  });

  const reanalyzeMutation = useMutation({
    mutationFn: () => analyzeConnection(activeConnectionId!),
    onSettled: (_data, err) => {
      // 409 ("already queued/running") is the same outcome as starting one - still refetch.
      if (err && !(err instanceof ApiError && err.status === 409)) return;
      queryClient.invalidateQueries({
        queryKey: ["knowledge-map", "summary", activeConnectionId],
      });
      queryClient.invalidateQueries({
        queryKey: ["knowledge-map", "items", activeConnectionId],
      });
    },
  });

  const itemsQuery = useQuery({
    queryKey: ["knowledge-map", "items", activeConnectionId],
    queryFn: async () => {
      const id = activeConnectionId!;
      const [tableMeanings, columnMeanings, relationships, rules] = await Promise.all([
        listAllKnowledgeItems(id, "table_meaning"),
        listAllKnowledgeItems(id, "column_meaning"),
        listAllKnowledgeItems(id, "relationship"),
        listAllKnowledgeItems(id, "rule"),
      ]);
      return { tableMeanings, columnMeanings, relationships, rules };
    },
    enabled: activeConnectionId !== null && summaryQuery.data?.snapshot_id != null,
  });

  return (
    <>
      <PageHeader
        title="Knowledge map"
        description="Tables, relationships and business rules the analyzer found in this connection."
        actions={
          connections.length > 0 ? (
            <div className="flex items-center gap-2">
              <Select
                value={activeConnectionId ?? ""}
                onChange={(e) => setConnectionId(e.target.value)}
                className="w-56"
              >
                {connections.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
              {activeConnectionId ? (
                <Button
                  size="sm"
                  variant="secondary"
                  loading={reanalyzeMutation.isPending}
                  disabled={
                    summaryQuery.data?.last_run_status != null &&
                    ANALYSIS_IN_PROGRESS.has(summaryQuery.data.last_run_status)
                  }
                  onClick={() => reanalyzeMutation.mutate()}
                >
                  Re-run analysis
                </Button>
              ) : null}
            </div>
          ) : undefined
        }
      />

      {connectionsQuery.isLoading ? <Skeleton className="h-[600px] w-full" /> : null}

      {connectionsQuery.isError ? (
        <ErrorState
          description={connectionsQuery.error.message}
          onRetry={() => connectionsQuery.refetch()}
        />
      ) : null}

      {connectionsQuery.isSuccess && connections.length === 0 ? (
        <EmptyState
          title="No connections yet"
          description="Connect a database to build its knowledge map."
        />
      ) : null}

      {activeConnectionId && summaryQuery.isLoading ? (
        <Skeleton className="h-[600px] w-full" />
      ) : null}

      {activeConnectionId && summaryQuery.isError ? (
        <ErrorState
          description={summaryQuery.error.message}
          onRetry={() => summaryQuery.refetch()}
        />
      ) : null}

      {activeConnectionId && summaryQuery.isSuccess && summaryQuery.data.snapshot_id == null ? (
        <EmptyState
          title={
            summaryQuery.data.last_run_status &&
            ANALYSIS_IN_PROGRESS.has(summaryQuery.data.last_run_status)
              ? "Analysis is running"
              : "Not analyzed yet"
          }
          description={
            summaryQuery.data.last_run_status &&
            ANALYSIS_IN_PROGRESS.has(summaryQuery.data.last_run_status)
              ? "This will refresh automatically once it finishes."
              : "Run an analysis on this connection to build its knowledge map."
          }
          action={
            summaryQuery.data.last_run_status &&
            ANALYSIS_IN_PROGRESS.has(summaryQuery.data.last_run_status) ? undefined : (
              <Button
                size="sm"
                loading={reanalyzeMutation.isPending}
                onClick={() => reanalyzeMutation.mutate()}
              >
                Analyze now
              </Button>
            )
          }
        />
      ) : null}

      {activeConnectionId && summaryQuery.data?.snapshot_id != null && itemsQuery.isLoading ? (
        <Skeleton className="h-[600px] w-full" />
      ) : null}

      {activeConnectionId && itemsQuery.isError ? (
        <ErrorState description={itemsQuery.error.message} onRetry={() => itemsQuery.refetch()} />
      ) : null}

      {itemsQuery.data ? (
        <KnowledgeMapView
          tableMeanings={itemsQuery.data.tableMeanings}
          columnMeanings={itemsQuery.data.columnMeanings}
          relationships={itemsQuery.data.relationships}
          rules={itemsQuery.data.rules}
        />
      ) : null}
    </>
  );
}
