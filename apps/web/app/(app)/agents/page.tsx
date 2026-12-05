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
import { EmptyState } from "@/src/components/ui/EmptyState";
import { FilterPills } from "@/src/components/ui/FilterPills";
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

function StatusBadge({ status }: { status: string }) {
  const color =
    status === "live"
      ? "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200"
      : status === "paused"
        ? "bg-yellow-100 text-yellow-800 dark:bg-yellow-900 dark:text-yellow-200"
        : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${color}`}>
      {status}
    </span>
  );
}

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

  return (
    <main className="mx-auto max-w-4xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Agents</h1>
        <button
          className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
          onClick={() => setShowForm((v) => !v)}
        >
          {showForm ? "Cancel" : "New agent"}
        </button>
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      {showForm && (
        <div className="mb-8 rounded border border-zinc-300 p-4 dark:border-zinc-700">
          <div className="grid grid-cols-2 gap-3">
            <input
              className="input"
              placeholder="Name"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <select
              className="input"
              value={connectionId}
              onChange={(e) => setConnectionId(e.target.value)}
            >
              {connections.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </div>
          <div className="mt-3 flex items-center justify-between">
            <label className="text-sm font-medium">Workflow JSON</label>
            <button
              className="text-xs underline"
              onClick={() =>
                setDefinitionText(JSON.stringify(EXAMPLE_DEFINITION, null, 2))
              }
            >
              Load example
            </button>
          </div>
          <textarea
            className="input mt-1 h-64 w-full font-mono text-xs"
            value={definitionText}
            onChange={(e) => setDefinitionText(e.target.value)}
          />
          {validationErrors && validationErrors.length > 0 && (
            <ul className="mt-2 list-disc pl-5 text-xs text-red-600">
              {validationErrors.map((issue, i) => (
                <li key={i}>
                  <code>{issue.path || "/"}</code>: {issue.code} —{" "}
                  {issue.message}
                </li>
              ))}
            </ul>
          )}
          <div className="mt-4 flex gap-2">
            <button
              className="rounded border border-zinc-400 px-4 py-2 text-sm"
              onClick={handleValidate}
            >
              Validate
            </button>
            <button
              disabled={saving || !name || !connectionId}
              className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
              onClick={handleCreate}
            >
              Create
            </button>
          </div>
        </div>
      )}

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

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
            <th className="py-2">Name</th>
            <th className="py-2">Status</th>
            <th className="py-2">Trigger</th>
            <th className="py-2">Next run</th>
            <th className="py-2">Workflow</th>
            <th className="py-2 text-right">Cost (7d)</th>
          </tr>
        </thead>
        <tbody>
          {(agents ?? [])
            .filter((a) => statusFilter === "all" || a.status === statusFilter)
            .map((a) => {
              const wiring = workflowWiring(a);
              return (
                <tr
                  key={a.id}
                  className="border-b border-zinc-200 dark:border-zinc-800"
                >
                  <td className="py-2">
                    <Link href={`/agents/${a.id}/canvas`} className="underline">
                      {a.name}
                    </Link>
                  </td>
                  <td className="py-2">
                    <StatusBadge status={a.status} />
                  </td>
                  <td className="py-2">{a.trigger?.type ?? "—"}</td>
                  <td className="py-2">{a.trigger?.next_fire_at ?? "—"}</td>
                  <td className="py-2">
                    {wiring.total > 0 ? (
                      <SegmentedProgress total={wiring.total} filled={wiring.filled} />
                    ) : (
                      <span className="text-xs text-zinc-500">—</span>
                    )}
                  </td>
                  <td className="py-2 text-right text-xs text-zinc-500">
                    ${(costByAgent[a.id] ?? 0).toFixed(2)}
                  </td>
                </tr>
              );
            })}
        </tbody>
      </table>
      {agents !== null && agents.length === 0 && (
        <EmptyState
          title="No agents yet"
          description="Create an agent to wire a workflow up to one of your connections."
        />
      )}
      {agents !== null &&
        agents.length > 0 &&
        agents.filter((a) => statusFilter === "all" || a.status === statusFilter).length === 0 && (
          <EmptyState
            title="No agents with this status"
            description="Try a different filter above."
          />
        )}
    </main>
  );
}
