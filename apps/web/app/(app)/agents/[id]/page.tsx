"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import {
  AgentOut,
  ApiError,
  ValidateResponse,
  WorkflowOut,
  listAgentVersions,
  pauseAgent,
  publishAgent,
  resumeAgent,
  runAgent,
  getAgent,
  updateAgentWorkflow,
  validateWorkflow,
} from "@/lib/api-client/agents";
import { listRuns, RunOut } from "@/lib/api-client/runs";

type Tab = "overview" | "workflow" | "runs";
type WorkflowSubTab = "steps" | "json" | "versions";

interface WorkflowNode {
  id: string;
  type: string;
  config?: Record<string, unknown>;
}
interface WorkflowEdge {
  from: string;
  to: string;
  when?: string | null;
}

/** A plain-English numbered list, deterministically derived from the graph (R9's "Steps view"):
 * a breadth-first walk from the start node(s), each step naming the node type and its `when`. */
function describeSteps(definition: Record<string, unknown> | undefined): string[] {
  if (!definition) return [];
  const nodes = (definition.nodes as WorkflowNode[] | undefined) ?? [];
  const edges = (definition.edges as WorkflowEdge[] | undefined) ?? [];
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const incoming = new Set(edges.map((e) => e.to));
  const starts = nodes.filter((n) => !incoming.has(n.id)).map((n) => n.id);
  const outgoing = new Map<string, WorkflowEdge[]>();
  for (const e of edges) {
    outgoing.set(e.from, [...(outgoing.get(e.from) ?? []), e]);
  }
  const lines: string[] = [];
  const seen = new Set<string>();
  const queue = [...starts];
  while (queue.length > 0) {
    const id = queue.shift();
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const node = byId.get(id);
    if (node) lines.push(`${lines.length + 1}. ${node.type} (${node.id})`);
    for (const edge of outgoing.get(id) ?? []) {
      if (edge.when) lines.push(`   — when ${edge.when} →`);
      queue.push(edge.to);
    }
  }
  return lines;
}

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
  const [workflowSubTab, setWorkflowSubTab] = useState<WorkflowSubTab>("steps");
  const [draftText, setDraftText] = useState("");
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [validating, setValidating] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    getAgent(id)
      .then((a) => {
        setAgent(a);
        if (a.current_workflow) {
          setDraftText(JSON.stringify(a.current_workflow.definition, null, 2));
        }
      })
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load agent"),
      );
  }, [id]);

  // Debounced live validation of the JSON editor (R9: "live validation (debounced 500 ms)").
  useEffect(() => {
    if (workflowSubTab !== "json" || !draftText.trim()) return;
    const handle = setTimeout(() => {
      let definition: Record<string, unknown>;
      try {
        definition = JSON.parse(draftText);
      } catch {
        setValidation(null);
        return;
      }
      setValidating(true);
      validateWorkflow(definition)
        .then(setValidation)
        .catch(() => setValidation(null))
        .finally(() => setValidating(false));
    }, 500);
    return () => clearTimeout(handle);
  }, [draftText, workflowSubTab]);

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

  async function handleSaveDraft() {
    setError(null);
    setSaveMessage(null);
    try {
      const definition = JSON.parse(draftText);
      const workflow = await updateAgentWorkflow(id, { definition });
      setSaveMessage(`Saved draft v${workflow.version}.`);
      listAgentVersions(id)
        .then(setVersions)
        .catch(() => undefined);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? `${err.code}: ${err.message}`
          : err instanceof Error
            ? err.message
            : String(err),
      );
    }
  }

  function handleOpenVersion(v: WorkflowOut) {
    setDraftText(JSON.stringify(v.definition, null, 2));
    setWorkflowSubTab("json");
  }

  async function handleRestoreAsDraft(v: WorkflowOut) {
    setError(null);
    setSaveMessage(null);
    try {
      const workflow = await updateAgentWorkflow(id, { definition: v.definition });
      setDraftText(JSON.stringify(workflow.definition, null, 2));
      setSaveMessage(`Restored v${v.version} as new draft v${workflow.version}.`);
      listAgentVersions(id)
        .then(setVersions)
        .catch(() => undefined);
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  if (!agent) {
    return <main className="mx-auto max-w-4xl p-8">Loading…</main>;
  }

  const publishedDefinition = agent.current_workflow?.definition as
    | Record<string, unknown>
    | undefined;
  const diffCount =
    publishedDefinition &&
    JSON.stringify(publishedDefinition, null, 2) !== draftText
      ? "differs from the published version"
      : "matches the published version";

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
          {/* R9 note: the graph view (React Flow + dagre) is not implemented here; see
              docs/architecture/web-app.md's "Suggestions and the builder" section. Steps and the
              JSON editor (with live validation, save-draft and restore-as-new-draft) cover the
              same draft/published workflow this page already fetches. */}
          <nav className="flex gap-4 text-sm">
            {(["steps", "json", "versions"] as WorkflowSubTab[]).map((t) => (
              <button
                key={t}
                className={`-mb-px border-b-2 px-2 py-1 capitalize ${
                  workflowSubTab === t
                    ? "border-black font-medium dark:border-zinc-100"
                    : "border-transparent text-zinc-500"
                }`}
                onClick={() => setWorkflowSubTab(t)}
              >
                {t}
              </button>
            ))}
          </nav>

          {workflowSubTab === "steps" && (
            <ol className="mt-4 space-y-1 whitespace-pre-wrap font-mono text-xs">
              {describeSteps(agent.current_workflow?.definition).map((line, i) => (
                <li key={i}>{line}</li>
              ))}
              {!agent.current_workflow && (
                <li className="font-sans text-zinc-500">No published workflow yet.</li>
              )}
            </ol>
          )}

          {workflowSubTab === "json" && (
            <div className="mt-4">
              <p className="mb-2 text-xs text-zinc-500">
                Draft {publishedDefinition ? diffCount : "(no published version yet)"}.
              </p>
              <textarea
                className="input h-80 w-full font-mono text-xs"
                value={draftText}
                onChange={(e) => setDraftText(e.target.value)}
                spellCheck={false}
              />
              <div className="mt-2 flex gap-2">
                <button
                  className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
                  onClick={handleSaveDraft}
                >
                  Save draft
                </button>
                <button
                  className="rounded border border-zinc-400 px-4 py-2 text-sm"
                  onClick={() =>
                    agent.current_workflow &&
                    setDraftText(JSON.stringify(agent.current_workflow.definition, null, 2))
                  }
                >
                  Discard
                </button>
                {validating && <span className="self-center text-xs text-zinc-500">Validating…</span>}
              </div>
              {saveMessage && (
                <p className="mt-2 text-sm text-green-700 dark:text-green-400">{saveMessage}</p>
              )}
              {validation && (
                <div className="mt-3 space-y-1 text-xs">
                  {validation.errors.map((e, i) => (
                    <p key={i} className="text-red-600">
                      {e.path || "(root)"}: {e.code} — {e.message}
                    </p>
                  ))}
                  {validation.warnings.map((w, i) => (
                    <p key={i} className="text-amber-600 dark:text-amber-400">
                      {w.path || "(root)"}: {w.code} — {w.message}
                    </p>
                  ))}
                  {validation.valid &&
                    validation.errors.length === 0 &&
                    validation.warnings.length === 0 && (
                      <p className="text-zinc-500">Valid, no warnings.</p>
                    )}
                </div>
              )}
            </div>
          )}

          {workflowSubTab === "versions" && (
            <ul className="mt-4 text-sm">
              {(versions ?? []).map((v) => (
                <li
                  key={v.id}
                  className="flex items-center justify-between border-b border-zinc-200 py-2 dark:border-zinc-800"
                >
                  <span>
                    v{v.version} — {v.status}
                    {v.published_at ? ` (published ${v.published_at})` : ""}
                  </span>
                  <span className="flex gap-2">
                    <button className="underline" onClick={() => handleOpenVersion(v)}>
                      Open
                    </button>
                    <button className="underline" onClick={() => handleRestoreAsDraft(v)}>
                      Restore as new draft
                    </button>
                  </span>
                </li>
              ))}
            </ul>
          )}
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
