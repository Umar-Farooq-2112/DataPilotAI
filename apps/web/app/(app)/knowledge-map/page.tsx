"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { listConnections } from "@/lib/api-client/connections";
import {
  getKnowledgeMapSummary,
  listAllKnowledgeItems,
} from "@/lib/api-client/knowledge-map";
import { KnowledgeMapView } from "@/src/components/knowledge-map/KnowledgeMapView";
import { EmptyState, ErrorState, PageHeader, Select, Skeleton } from "@/src/components/ui";

export default function KnowledgeMapPage() {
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
          title="Not analyzed yet"
          description="Run an analysis on this connection to build its knowledge map."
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
