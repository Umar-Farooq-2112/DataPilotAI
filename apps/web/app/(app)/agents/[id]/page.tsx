"use client";

import Link from "next/link";
import { use, useEffect, useState } from "react";
import {
  AgentOut,
  ApiError,
  ValidateResponse,
  WorkflowOut,
  listAgentVersions,
  getAgent,
  updateAgentWorkflow,
  validateWorkflow,
} from "@/lib/api-client/agents";
import { listRuns, RunOut } from "@/lib/api-client/runs";
import { StatusRow } from "@/src/components/ui/StatusRow";
import { describeSteps } from "@/src/lib/workflow/steps";
import type { WorkflowDefinition } from "@/src/lib/workflow/types";

// SPEC-016 R14: the "overview" tab (publish/pause/resume, manual run) moved into the canvas's
// settings drawer — this page now only holds the list-shaped views that don't belong on a
// canvas: the workflow tab's "json"/"versions" sub-tabs, and the runs list.
type Tab = "workflow" | "runs";
type WorkflowSubTab = "steps" | "json" | "versions";

export default function AgentDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const [agent, setAgent] = useState<AgentOut | null>(null);
  const [versions, setVersions] = useState<WorkflowOut[] | null>(null);
  const [runs, setRuns] = useState<RunOut[] | null>(null);
  const [tab, setTab] = useState<Tab>("workflow");
  const [error, setError] = useState<string | null>(null);
  const [workflowSubTab, setWorkflowSubTab] = useState<WorkflowSubTab>("steps");
  const [draftText, setDraftText] = useState("");
  // The in-memory `definition` object both the Canvas and JSON sub-tabs edit (R6 parity):
  // `draftText` is kept as its serialized mirror so the JSON textarea always matches it.
  const [definition, setDefinition] = useState<WorkflowDefinition | null>(null);
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [validating, setValidating] = useState(false);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  useEffect(() => {
    getAgent(id)
      .then((a) => {
        setAgent(a);
        if (a.current_workflow) {
          setDraftText(JSON.stringify(a.current_workflow.definition, null, 2));
          setDefinition(a.current_workflow.definition as WorkflowDefinition);
        }
      })
      .catch((err) =>
        setError(err instanceof Error ? err.message : "failed to load agent"),
      );
  }, [id]);

  /** The JSON textarea's onChange: keeps `draftText` as the raw text (so invalid JSON mid-edit
   * isn't clobbered) and `definition` in sync whenever it currently parses (R6). */
  function handleDraftTextChange(text: string) {
    setDraftText(text);
    try {
      setDefinition(JSON.parse(text) as WorkflowDefinition);
    } catch {
      // Invalid JSON mid-keystroke: `definition` (and the canvas) keep showing the last valid
      // value, same as the JSON tab's own validator does for `{valid: false}`.
    }
  }

  // Debounced live validation (R9), shared by the full-page canvas (via save-then-reload, R12)
  // and the JSON sub-tab (R6): runs whenever the in-memory `definition` changes.
  useEffect(() => {
    if (!definition) return;
    const handle = setTimeout(() => {
      setValidating(true);
      validateWorkflow(definition as unknown as Record<string, unknown>)
        .then(setValidation)
        .catch(() => setValidation(null))
        .finally(() => setValidating(false));
    }, 500);
    return () => clearTimeout(handle);
  }, [definition]);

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

  async function handleSaveDraft() {
    setError(null);
    setSaveMessage(null);
    try {
      const toSave = definition ?? JSON.parse(draftText);
      const workflow = await updateAgentWorkflow(id, { definition: toSave });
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
    setDefinition(v.definition as WorkflowDefinition);
    setWorkflowSubTab("json");
  }

  async function handleRestoreAsDraft(v: WorkflowOut) {
    setError(null);
    setSaveMessage(null);
    try {
      const workflow = await updateAgentWorkflow(id, { definition: v.definition });
      setDraftText(JSON.stringify(workflow.definition, null, 2));
      setDefinition(workflow.definition as WorkflowDefinition);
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

      <nav className="mt-6 flex gap-4 border-b border-zinc-300 text-sm dark:border-zinc-700">
        {(["workflow", "runs"] as Tab[]).map((t) => (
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

      {tab === "workflow" && (
        <div className="mt-6">
          {/* SPEC-016 R12: the visual canvas is now its own full-page route; "json" stays here as
              the explicit escape hatch, both editing the same in-memory `definition` (R6). */}
          <div className="flex items-center justify-between gap-4">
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
            <Link
              href={`/agents/${id}/canvas`}
              className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
            >
              Open canvas
            </Link>
          </div>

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
                onChange={(e) => handleDraftTextChange(e.target.value)}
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
                  onClick={() => {
                    if (!agent.current_workflow) return;
                    setDraftText(JSON.stringify(agent.current_workflow.definition, null, 2));
                    setDefinition(agent.current_workflow.definition as WorkflowDefinition);
                  }}
                >
                  Discard
                </button>
                {validating && <span className="self-center text-xs text-zinc-500">Validating…</span>}
              </div>
              {saveMessage && (
                <p className="mt-2 text-sm text-green-700 dark:text-green-400">{saveMessage}</p>
              )}
              {validation && (
                <div className="mt-3">
                  {validation.errors.map((e, i) => (
                    <StatusRow
                      key={`error-${i}`}
                      tone="cancelled"
                      label={`${e.path || "(root)"}: ${e.message}`}
                      trailing="Error"
                    />
                  ))}
                  {validation.warnings.map((w, i) => (
                    <StatusRow
                      key={`warning-${i}`}
                      tone="warning"
                      label={`${w.path || "(root)"}: ${w.message}`}
                      trailing="Warning"
                    />
                  ))}
                  {validation.valid &&
                    validation.errors.length === 0 &&
                    validation.warnings.length === 0 && (
                      <StatusRow tone="done" label="Workflow definition" trailing="Valid" />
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
