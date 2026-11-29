"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import {
  AgentOut,
  ApiError,
  WorkflowOut,
  listAgentVersions,
  pauseAgent,
  publishAgent,
  resumeAgent,
  runAgent,
  getAgent,
} from "@/lib/api-client/agents";
import { listRuns, RunOut } from "@/lib/api-client/runs";

type Tab = "overview" | "workflow" | "runs";

export default function AgentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const [agent, setAgent] = useState<AgentOut | null>(null);
  const [versions, setVersions] = useState<WorkflowOut[] | null>(null);
  const [runs, setRuns] = useState<RunOut[] | null>(null);
  const [tab, setTab] = useState<Tab>("overview");
  const [error, setError] = useState<string | null>(null);
  const [inputText, setInputText] = useState("{}");
  const [runMessage, setRunMessage] = useState<string | null>(null);

  useEffect(() => {
    getAgent(id)
      .then(setAgent)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load agent"),
      );
  }, [id]);

  useEffect(() => {
    if (tab === "workflow") {
      listAgentVersions(id)
        .then(setVersions)
        .catch(() => undefined);
    }
    if (tab === "runs") {
      listRuns({ agent_id: id })
        .then(setRuns)
        .catch(() => undefined);
    }
  }, [tab, id]);

  async function handleAction(action: () => Promise<AgentOut>) {
    setError(null);
    try {
      setAgent(await action());
    } catch (err) {
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  async function handleRunNow() {
    setRunMessage(null);
    setError(null);
    try {
      const input = inputText.trim() ? JSON.parse(inputText) : {};
      const { run_id } = await runAgent(id, { input });
      setRunMessage(`Started run ${run_id}.`);
    } catch (err) {
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  if (!agent) {
    return <main className="mx-auto max-w-4xl p-8">Loading…</main>;
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="text-2xl font-semibold">{agent.name}</h1>
      <p className="mt-1 text-sm text-zinc-500">
        Status: {agent.status} · Connection: {agent.connection_id}
      </p>

      {error && <p className="mt-4 text-sm text-red-600">{error}</p>}
      {runMessage && (
        <p className="mt-4 text-sm text-green-700 dark:text-green-400">
          {runMessage}
        </p>
      )}

      <nav className="mt-6 flex gap-4 border-b border-zinc-300 text-sm dark:border-zinc-700">
        {(["overview", "workflow", "runs"] as Tab[]).map((t) => (
          <button
            key={t}
            className={`-mb-px border-b-2 px-2 py-2 capitalize ${
              tab === t
                ? "border-black font-medium dark:border-zinc-100"
                : "border-transparent text-zinc-500"
            }`}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <div className="mt-6 space-y-4">
          <div className="flex gap-2">
            {agent.status === "draft" && (
              <button
                className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
                onClick={() => handleAction(() => publishAgent(id))}
              >
                Publish
              </button>
            )}
            {agent.status === "live" && (
              <button
                className="rounded border border-zinc-400 px-4 py-2 text-sm"
                onClick={() => handleAction(() => pauseAgent(id))}
              >
                Pause
              </button>
            )}
            {agent.status === "paused" && (
              <button
                className="rounded border border-zinc-400 px-4 py-2 text-sm"
                onClick={() => handleAction(() => resumeAgent(id))}
              >
                Resume
              </button>
            )}
          </div>

          {agent.status !== "draft" && (
            <div>
              <label className="text-sm font-medium">
                Manual run input (JSON)
              </label>
              <textarea
                className="input mt-1 h-24 w-full font-mono text-xs"
                value={inputText}
                onChange={(e) => setInputText(e.target.value)}
              />
              <button
                className="mt-2 rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
                onClick={handleRunNow}
              >
                Run now
              </button>
            </div>
          )}
        </div>
      )}

      {tab === "workflow" && (
        <div className="mt-6">
          {agent.current_workflow && (
            <pre className="overflow-auto rounded bg-zinc-100 p-4 text-xs dark:bg-zinc-900">
              {JSON.stringify(agent.current_workflow.definition, null, 2)}
            </pre>
          )}
          <h2 className="mt-6 text-sm font-medium">Versions</h2>
          <ul className="mt-2 text-sm">
            {(versions ?? []).map((v) => (
              <li
                key={v.id}
                className="border-b border-zinc-200 py-1 dark:border-zinc-800"
              >
                v{v.version} — {v.status}
                {v.published_at ? ` (published ${v.published_at})` : ""}
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === "runs" && (
        <ul className="mt-6 text-sm">
          {(runs ?? []).map((r) => (
            <li
              key={r.id}
              className="border-b border-zinc-200 py-2 dark:border-zinc-800"
            >
              <Link href={`/runs/${r.id}`} className="underline">
                {r.id}
              </Link>{" "}
              — {r.status}
            </li>
          ))}
          {runs !== null && runs.length === 0 && (
            <p className="text-zinc-500">No runs yet.</p>
          )}
        </ul>
      )}
    </main>
  );
}
