"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { listConnections } from "@/lib/api-client/connections";
import { listMcpEndpoints } from "@/lib/api-client/mcp";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  PageHeader,
  Skeleton,
} from "@/src/components/ui";

function McpIconBadge() {
  return (
    <span
      aria-hidden="true"
      className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary"
    >
      <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth={1.5} className="h-5 w-5">
        <rect x="3" y="4" width="14" height="12" rx="2" />
        <path d="M7 8.5h2M7 11.5h6" strokeLinecap="round" />
      </svg>
    </span>
  );
}

/** SPEC-016 R15: the MCP endpoints list - name, connection, status, tool counts, created date, a
 * prominent create CTA. */
export function McpEndpointsList() {
  const endpointsQuery = useQuery({
    queryKey: ["mcp-endpoints"],
    queryFn: listMcpEndpoints,
  });
  const connectionsQuery = useQuery({
    queryKey: ["connections"],
    queryFn: listConnections,
  });

  const connectionName = (id: string) =>
    connectionsQuery.data?.find((c) => c.id === id)?.name ?? id;

  return (
    <>
      <PageHeader
        title="MCP Endpoints"
        description="Expose tables as MCP tools agents and external clients can call."
        actions={
          <Link href="/mcp-endpoints/new">
            <Button>New endpoint</Button>
          </Link>
        }
      />

      {endpointsQuery.isLoading ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {Array.from({ length: 2 }, (_, i) => (
            <Skeleton key={i} className="h-32 w-full" />
          ))}
        </div>
      ) : null}

      {endpointsQuery.isError ? (
        <ErrorState
          description={endpointsQuery.error.message}
          onRetry={() => endpointsQuery.refetch()}
        />
      ) : null}

      {endpointsQuery.isSuccess && endpointsQuery.data.length === 0 ? (
        <EmptyState
          title="No MCP endpoints yet"
          description="Create an endpoint to expose a connection's tables as MCP tools."
          action={
            <Link href="/mcp-endpoints/new">
              <Button>New endpoint</Button>
            </Link>
          }
        />
      ) : null}

      {endpointsQuery.isSuccess && endpointsQuery.data.length > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {endpointsQuery.data.map((endpoint) => (
            <Link key={endpoint.id} href={`/mcp-endpoints/${endpoint.id}`}>
              <Card className="h-full transition-all hover:border-primary/50 hover:shadow-md">
                <div className="flex items-start gap-3">
                  <McpIconBadge />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="truncate text-sm font-semibold text-foreground">
                        {endpoint.name}
                      </p>
                      <Badge tone={endpoint.enabled ? "success" : "neutral"}>
                        {endpoint.enabled ? "Enabled" : "Disabled"}
                      </Badge>
                    </div>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {connectionName(endpoint.connection_id)}
                    </p>
                    <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
                      <span>{endpoint.read_tool_count} read tools</span>
                      <span>·</span>
                      <span>{endpoint.write_tool_count} write tools</span>
                    </div>
                    <p className="mt-2 text-xs text-muted-foreground">
                      Created {new Date(endpoint.created_at).toLocaleDateString()}
                    </p>
                  </div>
                </div>
              </Card>
            </Link>
          ))}
        </div>
      ) : null}
    </>
  );
}
