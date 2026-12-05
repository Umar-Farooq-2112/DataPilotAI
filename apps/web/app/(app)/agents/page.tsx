"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  AgentOut,
  ApiError,
  createAgent,
  listAgents,
  validateWorkflow,
} from "@/lib/api-client/agents";
import { listConnections } from "@/lib/api-client/connections";
import type { ConnectionOut } from "@/lib/api-client/connections";
import { getCosts } from "@/lib/api-client/costs";
import {
  Badge,
  type BadgeTone,
  Button,
  Card,
  EmptyState,
  ErrorState,
  FilterPills,
  Input,
  PageHeader,
  Select,
  Table,
  Textarea,
} from "@/src/components/ui";
import { SegmentedProgress } from "@/src/components/ui/SegmentedProgress";

/** SPEC-016 R11: the agent list has no existing "N of M steps done" concept, so the segmented
 * progress indicator shows the closest analogous one already in the data — how many of the
 * workflow's nodes are wired into an edge, out of its total node count. */
function workflowWiring(agent: AgentOut): { total: number; filled: number } {
  const definition = agent.current_workflow?.definition as
    | { nodes?: { id: string }[]; edges?: { from: string; to: string }[] }
    | undefined;
  const nodes = definition?.nodes ?? [];
  const edges = definition?.edges ?? [];
  const wired = new Set<string>();
  for (const e of edges) {
    wired.add(e.from);
    wired.add(e.to);
  }
  return { total: nodes.length, filled: nodes.filter((n) => wired.has(n.id)).length };
}

const EXAMPLE_DEFINITION = {
  schema_version: 1,
  name: "Example agent",
  trigger: { type: "manual", config: {} },
  nodes: [
    {
      id: "find",
      type: "db_read",
      version: 1,
      config: { sql: "SELECT 1 AS one", max_rows: 10 },
    },
  ],
  edges: [],
};

const STATUS_TONE: Record<string, BadgeTone> = {
  live: "success",
  paused: "warning",
};

export default function AgentsPage() {
  const [agents, setAgents] = useState<AgentOut[] | null>(null);
  const [connections, setConnections] = useState<ConnectionOut[]>([]);
  const [costByAgent, setCostByAgent] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [connectionId, setConnectionId] = useState("");
  const [definitionText, setDefinitionText] = useState(
    JSON.stringify(EXAMPLE_DEFINITION, null, 2),
  );
  const [validationErrors, setValidationErrors] = useState<
    { path: string; code: string; message: string }[] | null
  >(null);
  const [saving, setSaving] = useState(false);
  const [statusFilter, setStatusFilter] = useState("all");

  async function refresh() {
    try {
      setAgents(await listAgents());
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to load agents");
    }
  }

  useEffect(() => {
    listAgents()
      .then(setAgents)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load agents"),
      );
    listConnections()
      .then((data) => {
        setConnections(data);
        if (data.length > 0) setConnectionId((id) => id || data[0].id);
      })
      .catch(() => undefined);
    // SPEC-014 R9: a cost badge next to each agent (last 7 days).
    const since = new Date();
    since.setDate(since.getDate() - 7);
    getCosts({ group_by: "agent", from: since.toISOString() })
      .then((data) => {
        const byAgent: Record<string, number> = {};
        for (const g of data.groups) byAgent[g.key] = g.usd;
        setCostByAgent(byAgent);
      })
      .catch(() => undefined);
  }, []);

  async function handleValidate() {
    setValidationErrors(null);
    try {
      const definition = JSON.parse(definitionText);
      const report = await validateWorkflow(definition);
      if (!report.valid) {
        setValidationErrors(report.errors);
      }
      return report.valid;
    } catch (err) {
      setValidationErrors([
        {
          path: "",
          code: "invalid_json",
          message: err instanceof Error ? err.message : "invalid JSON",
        },
      ]);
      return false;
    }
  }

  async function handleCreate() {
    setSaving(true);
    setError(null);
    try {
      const valid = await handleValidate();
      if (!valid) return;
      const definition = JSON.parse(definitionText);
      await createAgent({ name, connection_id: connectionId, definition });
      setShowForm(false);
      setName("");
      setDefinitionText(JSON.stringify(EXAMPLE_DEFINITION, null, 2));
      await refresh();
    } catch (err) {
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setSaving(false);
    }
  }

  const filteredAgents = (agents ?? []).filter(
    (a) => statusFilter === "all" || a.status === statusFilter,
  );

  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader
        title="Agents"
        actions={
          <Button variant={showForm ? "secondary" : "primary"} onClick={() => setShowForm((v) => !v)}>
            {showForm ? "Cancel" : "New agent"}
          </Button>
        }
      />

      {error ? (
        <div className="mb-4">
          <ErrorState description={error} />
        </div>
      ) : null}

      {showForm ? (
        <Card className="mb-8">
          <div className="grid grid-cols-2 gap-3">
            <Input placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
            <Select value={connectionId} onChange={(e) => setConnectionId(e.target.value)}>
              {connections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="mt-3 flex items-center justify-between">
            <label className="text-sm font-medium text-foreground">Workflow JSON</label>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => setDefinitionText(JSON.stringify(EXAMPLE_DEFINITION, null, 2))}
            >
              Load example
            </Button>
          </div>
          <Textarea
            className="mt-1 h-64 font-mono text-xs"
            value={definitionText}
            onChange={(e) => setDefinitionText(e.target.value)}
          />
          {validationErrors && validationErrors.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-xs text-danger">
              {validationErrors.map((issue, i) => (
                <li key={i}>
                  <code>{issue.path || "/"}</code>: {issue.code} — {issue.message}
                </li>
              ))}
            </ul>
          )}
          <div className="mt-4 flex gap-2">
            <Button variant="secondary" onClick={handleValidate}>
              Validate
            </Button>
            <Button disabled={!name || !connectionId} loading={saving} onClick={handleCreate}>
              Create
            </Button>
          </div>
        </Card>
      ) : null}

      <FilterPills
        className="mb-4"
        value={statusFilter}
        onChange={setStatusFilter}
        options={[
          { key: "all", label: "All", count: (agents ?? []).length },
          ...[...new Set((agents ?? []).map((a) => a.status))].sort().map((status) => ({
            key: status,
            label: status[0].toUpperCase() + status.slice(1),
            count: (agents ?? []).filter((a) => a.status === status).length,
          })),
        ]}
      />

      {agents !== null && agents.length === 0 ? (
        <EmptyState
          title="No agents yet"
          description="Create an agent to wire a workflow up to one of your connections."
        />
      ) : agents !== null && filteredAgents.length === 0 ? (
        <EmptyState title="No agents with this status" description="Try a different filter above." />
      ) : (
        <Table
          columns={[
            {
              key: "name",
              header: "Name",
              render: (a: AgentOut) => (
                <Link href={`/agents/${a.id}/canvas`} className="font-medium text-primary hover:underline">
                  {a.name}
                </Link>
              ),
            },
            {
              key: "status",
              header: "Status",
              render: (a: AgentOut) => (
                <Badge tone={STATUS_TONE[a.status] ?? "neutral"}>{a.status}</Badge>
              ),
            },
            { key: "trigger", header: "Trigger", render: (a: AgentOut) => a.trigger?.type ?? "—" },
            {
              key: "next_run",
              header: "Next run",
              render: (a: AgentOut) => a.trigger?.next_fire_at ?? "—",
            },
            {
              key: "workflow",
              header: "Workflow",
              render: (a: AgentOut) => {
                const wiring = workflowWiring(a);
                return wiring.total > 0 ? (
                  <SegmentedProgress total={wiring.total} filled={wiring.filled} />
                ) : (
                  <span className="text-xs text-muted-foreground">—</span>
                );
              },
            },
            {
              key: "cost",
              header: "Cost (7d)",
              render: (a: AgentOut) => `$${(costByAgent[a.id] ?? 0).toFixed(2)}`,
            },
          ]}
          rows={filteredAgents}
          rowKey={(a) => a.id}
          isLoading={agents === null}
        />
      )}
    </main>
  );
}
