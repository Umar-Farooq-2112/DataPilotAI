"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ConnectionOut, listConnections } from "@/lib/api-client/connections";
import { getRun, getStepPayload } from "@/lib/api-client/runs";
import {
  ApiError,
  SuggestionOut,
  buildSuggestion,
  dismissSuggestion,
  generateAgent,
  listSuggestions,
  refreshSuggestions,
} from "@/lib/api-client/suggestions";
import {
  Badge,
  Button,
  Card,
  EmptyState,
  ErrorState,
  PageHeader,
  Select,
  Textarea,
} from "@/src/components/ui";

const TERMINAL_STATUSES = ["succeeded", "failed", "cancelled"];
const POLL_MS = 2_000;

interface BuildResult {
  agent_id?: string;
  explanation?: string;
  assumptions?: string[];
  warnings?: { message: string }[];
  review?: { satisfies: boolean; concerns: string[] };
}

async function pollRun(runId: string): Promise<string> {
  for (;;) {
    const run = await getRun(runId);
    if (TERMINAL_STATUSES.includes(run.run.status)) return run.run.status;
    await new Promise((r) => setTimeout(r, POLL_MS));
  }
}

async function pollBuildResult(runId: string): Promise<BuildResult | null> {
  const status = await pollRun(runId);
  if (status !== "succeeded") return null;
  const detail = await getRun(runId);
  const persistStep = detail.steps.find((s) => s.node_id === "build_persist");
  if (!persistStep || !persistStep.has_output) return null;
  const payload = await getStepPayload(persistStep.id, "output");
  return payload.payload as BuildResult;
}

function evidenceChips(evidence: Record<string, unknown>): string[] {
  return Object.entries(evidence)
    .filter(([k]) => !["impact", "confidence", "feasibility"].includes(k))
    .slice(0, 4)
    .map(([k, v]) => `${k}: ${typeof v === "number" ? v.toLocaleString() : v}`);
}

export default function SuggestionsPage() {
  const [connections, setConnections] = useState<ConnectionOut[] | null>(null);
  const [connectionId, setConnectionId] = useState<string>("");
  const [suggestions, setSuggestions] = useState<SuggestionOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [buildingId, setBuildingId] = useState<string | null>(null);
  const [request, setRequest] = useState("");
  const [asking, setAsking] = useState(false);
  const [askResult, setAskResult] = useState<BuildResult | null>(null);

  useEffect(() => {
    listConnections()
      .then((rows) => {
        setConnections(rows);
        if (rows.length > 0) setConnectionId(rows[0].id);
      })
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load connections"),
      );
  }, []);

  async function load() {
    if (!connectionId) return;
    try {
      setSuggestions(await listSuggestions({ connection_id: connectionId, status: "new" }));
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  useEffect(() => {
    if (!connectionId) return;
    listSuggestions({ connection_id: connectionId, status: "new" })
      .then(setSuggestions)
      .catch((err) =>
        setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err)),
      );
  }, [connectionId]);

  async function handleRefresh() {
    setError(null);
    setRefreshing(true);
    try {
      const { run_id } = await refreshSuggestions(connectionId);
      await pollRun(run_id);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setRefreshing(false);
    }
  }

  async function handleBuild(id: string) {
    setError(null);
    setBuildingId(id);
    try {
      await buildSuggestion(id);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setBuildingId(null);
    }
  }

  async function handleDismiss(id: string) {
    setError(null);
    try {
      await dismissSuggestion(id);
      await load();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  async function handleAsk() {
    if (!request.trim()) return;
    setError(null);
    setAsking(true);
    setAskResult(null);
    try {
      const { run_id } = await generateAgent({ connection_id: connectionId, request });
      const result = await pollBuildResult(run_id);
      setAskResult(result ?? { explanation: "The build did not succeed; see Runs for detail." });
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setAsking(false);
    }
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader title="Suggestions" />

      <div className="mb-4 flex items-center gap-3">
        <label htmlFor="connection" className="text-sm font-medium text-foreground">
          Connection
        </label>
        <Select
          id="connection"
          className="w-auto"
          value={connectionId}
          onChange={(e) => setConnectionId(e.target.value)}
        >
          {(connections ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
        <Button onClick={handleRefresh} disabled={!connectionId} loading={refreshing}>
          Refresh suggestions
        </Button>
      </div>

      {error ? (
        <div className="mb-4">
          <ErrorState description={error} />
        </div>
      ) : null}

      {connections !== null && connections.length === 0 ? (
        <EmptyState
          title="No connections yet"
          description="Add one and analyze it first."
          action={
            <Link href="/connections">
              <Button variant="secondary">Add a connection</Button>
            </Link>
          }
        />
      ) : null}

      <div className="space-y-3">
        {(suggestions ?? []).map((s) => (
          <Card key={s.id}>
            <div className="flex items-start justify-between gap-4">
              <div>
                <Badge className="mr-2 uppercase">{s.kind}</Badge>
                <span className="font-medium text-foreground">{s.title}</span>
                {s.description && (
                  <p className="mt-1 text-sm text-muted-foreground">{s.description}</p>
                )}
                {s.rationale && (
                  <p className="mt-1 text-xs text-muted-foreground">{s.rationale}</p>
                )}
                <div className="mt-2 flex flex-wrap gap-2">
                  {evidenceChips(s.evidence).map((chip) => (
                    <span
                      key={chip}
                      className="rounded bg-surface-muted px-2 py-0.5 text-xs text-foreground"
                      title={`score ${s.score?.toFixed(2) ?? "?"} (impact ${s.evidence.impact}, confidence ${s.evidence.confidence}, feasibility ${s.evidence.feasibility})`}
                    >
                      {chip}
                    </span>
                  ))}
                </div>
              </div>
              <div className="flex shrink-0 gap-2">
                <Button
                  size="sm"
                  onClick={() => handleBuild(s.id)}
                  loading={buildingId === s.id}
                >
                  Build
                </Button>
                <Button variant="secondary" size="sm" onClick={() => handleDismiss(s.id)}>
                  Dismiss
                </Button>
              </div>
            </div>
          </Card>
        ))}
        {suggestions !== null && suggestions.length === 0 && (
          <EmptyState
            title="No suggestions yet"
            description="Analyze this connection, then refresh suggestions."
          />
        )}
      </div>

      <Card className="mt-10">
        <h2 className="mb-2 text-sm font-semibold text-foreground">Ask for something else</h2>
        <Textarea
          className="h-20"
          placeholder="e.g. Follow up on customers who haven't ordered in 30 days"
          value={request}
          onChange={(e) => setRequest(e.target.value)}
        />
        <Button className="mt-2" onClick={handleAsk} disabled={!request.trim()} loading={asking}>
          Build it
        </Button>

        {askResult && (
          <div className="mt-4 space-y-3 text-sm">
            {askResult.explanation && <p className="text-foreground">{askResult.explanation}</p>}
            {askResult.assumptions && askResult.assumptions.length > 0 && (
              <div className="rounded-lg border border-border bg-surface-muted/40 p-3">
                <p className="font-medium text-foreground">Assumptions</p>
                <ul className="mt-1 list-inside list-disc text-muted-foreground">
                  {askResult.assumptions.map((a, i) => (
                    <li key={i}>{a}</li>
                  ))}
                </ul>
              </div>
            )}
            {askResult.warnings && askResult.warnings.length > 0 && (
              <div className="rounded-lg border border-warning/30 bg-warning/5 p-3">
                <p className="font-medium text-warning">Warnings</p>
                <ul className="mt-1 list-inside list-disc text-muted-foreground">
                  {askResult.warnings.map((w, i) => (
                    <li key={i}>{w.message}</li>
                  ))}
                </ul>
              </div>
            )}
            {askResult.review && (
              <p className="text-muted-foreground">
                Review: {askResult.review.satisfies ? "looks right" : "has concerns"}
                {askResult.review.concerns.length > 0 &&
                  ` — ${askResult.review.concerns.join("; ")}`}
              </p>
            )}
            {askResult.agent_id && (
              <Link
                href={`/agents/${askResult.agent_id}`}
                className="inline-block font-medium text-primary hover:underline"
              >
                Open the agent
              </Link>
            )}
          </div>
        )}
      </Card>
    </main>
  );
}
