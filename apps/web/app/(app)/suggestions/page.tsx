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
      <h1 className="mb-6 text-2xl font-semibold">Suggestions</h1>

      <div className="mb-4 flex items-center gap-3 text-sm">
        <label htmlFor="connection" className="font-medium">
          Connection
        </label>
        <select
          id="connection"
          className="input"
          value={connectionId}
          onChange={(e) => setConnectionId(e.target.value)}
        >
          {(connections ?? []).map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <button
          className="rounded bg-black px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-black"
          onClick={handleRefresh}
          disabled={!connectionId || refreshing}
        >
          {refreshing ? "Refreshing…" : "Refresh suggestions"}
        </button>
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}

      {connections !== null && connections.length === 0 && (
        <p className="text-sm text-zinc-500">
          No connections yet.{" "}
          <Link href="/connections" className="underline">
            Add one
          </Link>{" "}
          and analyze it first.
        </p>
      )}

      <div className="space-y-3">
        {(suggestions ?? []).map((s) => (
          <div
            key={s.id}
            className="rounded border border-zinc-300 p-4 dark:border-zinc-700"
          >
            <div className="flex items-start justify-between gap-4">
              <div>
                <span className="mr-2 rounded bg-zinc-200 px-2 py-0.5 text-xs font-medium uppercase dark:bg-zinc-800">
                  {s.kind}
                </span>
                <span className="font-medium">{s.title}</span>
                {s.description && (
                  <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">
                    {s.description}
                  </p>
                )}
                {s.rationale && (
                  <p className="mt-1 text-xs text-zinc-500">{s.rationale}</p>
                )}
                <div className="mt-2 flex flex-wrap gap-2">
                  {evidenceChips(s.evidence).map((chip) => (
                    <span
                      key={chip}
                      className="rounded bg-zinc-100 px-2 py-0.5 text-xs dark:bg-zinc-900"
                      title={`score ${s.score?.toFixed(2) ?? "?"} (impact ${s.evidence.impact}, confidence ${s.evidence.confidence}, feasibility ${s.evidence.feasibility})`}
                    >
                      {chip}
                    </span>
                  ))}
                </div>
              </div>
              <div className="flex shrink-0 gap-2">
                <button
                  className="rounded bg-black px-3 py-1.5 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-black"
                  onClick={() => handleBuild(s.id)}
                  disabled={buildingId === s.id}
                >
                  {buildingId === s.id ? "Building…" : "Build"}
                </button>
                <button
                  className="rounded border border-zinc-400 px-3 py-1.5 text-sm"
                  onClick={() => handleDismiss(s.id)}
                >
                  Dismiss
                </button>
              </div>
            </div>
          </div>
        ))}
        {suggestions !== null && suggestions.length === 0 && (
          <p className="text-sm text-zinc-500">
            No suggestions yet. Analyze this connection, then refresh suggestions.
          </p>
        )}
      </div>

      <div className="mt-10 rounded border border-zinc-300 p-4 dark:border-zinc-700">
        <h2 className="mb-2 text-sm font-medium">Ask for something else</h2>
        <textarea
          className="input h-20 w-full text-sm"
          placeholder="e.g. Follow up on customers who haven't ordered in 30 days"
          value={request}
          onChange={(e) => setRequest(e.target.value)}
        />
        <button
          className="mt-2 rounded bg-black px-4 py-2 text-sm font-medium text-white disabled:opacity-50 dark:bg-zinc-100 dark:text-black"
          onClick={handleAsk}
          disabled={asking || !request.trim()}
        >
          {asking ? "Building…" : "Build it"}
        </button>

        {askResult && (
          <div className="mt-4 space-y-2 text-sm">
            {askResult.explanation && <p>{askResult.explanation}</p>}
            {askResult.assumptions && askResult.assumptions.length > 0 && (
              <div>
                <p className="font-medium">Assumptions</p>
                <ul className="list-inside list-disc text-zinc-600 dark:text-zinc-400">
                  {askResult.assumptions.map((a, i) => (
                    <li key={i}>{a}</li>
                  ))}
                </ul>
              </div>
            )}
            {askResult.warnings && askResult.warnings.length > 0 && (
              <div>
                <p className="font-medium">Warnings</p>
                <ul className="list-inside list-disc text-zinc-600 dark:text-zinc-400">
                  {askResult.warnings.map((w, i) => (
                    <li key={i}>{w.message}</li>
                  ))}
                </ul>
              </div>
            )}
            {askResult.review && (
              <p className="text-zinc-600 dark:text-zinc-400">
                Review: {askResult.review.satisfies ? "looks right" : "has concerns"}
                {askResult.review.concerns.length > 0 &&
                  ` — ${askResult.review.concerns.join("; ")}`}
              </p>
            )}
            {askResult.agent_id && (
              <Link
                href={`/agents/${askResult.agent_id}`}
                className="inline-block font-medium underline"
              >
                Open the agent
              </Link>
            )}
          </div>
        )}
      </div>
    </main>
  );
}
