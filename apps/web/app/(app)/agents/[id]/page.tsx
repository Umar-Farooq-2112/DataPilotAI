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
import {
  Badge,
  type BadgeTone,
  Button,
  Card,
  EmptyState,
  ErrorState,
  Skeleton,
  Table,
  Textarea,
} from "@/src/components/ui";
import { StatusRow } from "@/src/components/ui/StatusRow";
import { describeSteps } from "@/src/lib/workflow/steps";
import type { WorkflowDefinition } from "@/src/lib/workflow/types";

// SPEC-016 R14: the "overview" tab (publish/pause/resume, manual run) moved into the canvas's
// settings drawer — this page now only holds the list-shaped views that don't belong on a
// canvas: the workflow tab's "json"/"versions" sub-tabs, and the runs list.
type Tab = "workflow" | "runs";
type WorkflowSubTab = "steps" | "json" | "versions";

const RUN_STATUS_TONE: Record<string, BadgeTone> = {
  succeeded: "success",
  failed: "danger",
  cancelled: "neutral",
  queued: "primary",
  running: "primary",
  waiting_approval: "warning",
};

/** Splits `describeSteps()`'s flat line list - `"1. node (id)"` steps interleaved with indented
 * `"— when x →"` condition lines - into steps each carrying their own condition lines, so the
 * workflow can render as a numbered stepper instead of a monospace text dump. */
function groupStepLines(lines: string[]): { title: string; conditions: string[] }[] {
  const steps: { title: string; conditions: string[] }[] = [];
  for (const line of lines) {
    const stepMatch = /^\d+\.\s(.+)$/.exec(line);
    if (stepMatch) {
      steps.push({ title: stepMatch[1], conditions: [] });
    } else if (steps.length > 0) {
      steps[steps.length - 1].conditions.push(line.trim());
    }
  }
  return steps;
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
    return (
      <main className="mx-auto max-w-4xl p-8">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="mt-2 h-4 w-72" />
      </main>
    );
  }

  const publishedDefinition = agent.current_workflow?.definition as
    | Record<string, unknown>
    | undefined;
  const diffCount =
    publishedDefinition &&
    JSON.stringify(publishedDefinition, null, 2) !== draftText
      ? "differs from the published version"
      : "matches the published version";
  const steps = groupStepLines(describeSteps(agent.current_workflow?.definition));

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="text-2xl font-semibold text-foreground">{agent.name}</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Status: {agent.status} · Connection: {agent.connection_id}
      </p>

      {error ? (
        <div className="mt-4">
          <ErrorState description={error} />
        </div>
      ) : null}

      <nav role="tablist" className="mt-6 flex gap-4 border-b border-border text-sm">
        {(["workflow", "runs"] as Tab[]).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            className={`-mb-px border-b-2 px-2 py-2 capitalize transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
              tab === t
                ? "border-primary font-medium text-foreground"
                : "border-transparent text-muted-foreground hover:border-border hover:text-foreground"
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
            <nav role="tablist" className="flex gap-4 text-sm">
              {(["steps", "json", "versions"] as WorkflowSubTab[]).map((t) => (
                <button
                  key={t}
                  type="button"
                  role="tab"
                  aria-selected={workflowSubTab === t}
                  className={`-mb-px border-b-2 px-2 py-1 capitalize transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                    workflowSubTab === t
                      ? "border-primary font-medium text-foreground"
                      : "border-transparent text-muted-foreground hover:border-border hover:text-foreground"
                  }`}
                  onClick={() => setWorkflowSubTab(t)}
                >
                  {t}
                </button>
              ))}
            </nav>
            <Link href={`/agents/${id}/canvas`}>
              <Button>Open canvas</Button>
            </Link>
          </div>

          {workflowSubTab === "steps" &&
            (steps.length > 0 ? (
              <ol className="mt-4 space-y-3">
                {steps.map((step, i) => (
                  <li key={i} className="flex gap-3">
                    <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full border border-border bg-surface-muted text-xs font-semibold text-foreground">
                      {i + 1}
                    </span>
                    <div>
                      <p className="font-medium text-foreground">{step.title}</p>
                      {step.conditions.map((c, j) => (
                        <p key={j} className="text-xs text-muted-foreground">
                          {c}
                        </p>
                      ))}
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="mt-4 text-sm text-muted-foreground">No published workflow yet.</p>
            ))}

          {workflowSubTab === "json" && (
            <div className="mt-4">
              <p className="mb-2 text-xs text-muted-foreground">
                Draft {publishedDefinition ? diffCount : "(no published version yet)"}.
              </p>
              <Textarea
                className="h-80 font-mono text-xs"
                value={draftText}
                onChange={(e) => handleDraftTextChange(e.target.value)}
                spellCheck={false}
              />
              <div className="mt-2 flex items-center gap-2">
                <Button onClick={handleSaveDraft}>Save draft</Button>
                <Button
                  variant="secondary"
                  onClick={() => {
                    if (!agent.current_workflow) return;
                    setDraftText(JSON.stringify(agent.current_workflow.definition, null, 2));
                    setDefinition(agent.current_workflow.definition as WorkflowDefinition);
                  }}
                >
                  Discard
                </Button>
                {validating && (
                  <span className="text-xs text-muted-foreground">Validating…</span>
                )}
              </div>
              {saveMessage && <p className="mt-2 text-sm text-success">{saveMessage}</p>}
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

          {workflowSubTab === "versions" &&
            (versions && versions.length === 0 ? (
              <EmptyState title="No versions yet" />
            ) : (
              <div className="mt-4 space-y-2">
                {(versions ?? []).map((v) => (
                  <Card key={v.id} className="flex items-center justify-between">
                    <span className="text-sm text-foreground">
                      v{v.version} — {v.status}
                      {v.published_at ? ` (published ${v.published_at})` : ""}
                    </span>
                    <span className="flex gap-2">
                      <Button variant="ghost" size="sm" onClick={() => handleOpenVersion(v)}>
                        Open
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => handleRestoreAsDraft(v)}>
                        Restore as new draft
                      </Button>
                    </span>
                  </Card>
                ))}
              </div>
            ))}
        </div>
      )}

      {tab === "runs" &&
        (runs !== null && runs.length === 0 ? (
          <div className="mt-6">
            <EmptyState title="No runs yet" />
          </div>
        ) : (
          <div className="mt-6">
            <Table
              columns={[
                {
                  key: "id",
                  header: "Run",
                  render: (r: RunOut) => (
                    <Link href={`/runs/${r.id}`} className="font-medium text-primary hover:underline">
                      {r.id}
                    </Link>
                  ),
                },
                {
                  key: "status",
                  header: "Status",
                  render: (r: RunOut) => (
                    <Badge tone={RUN_STATUS_TONE[r.status] ?? "neutral"}>{r.status}</Badge>
                  ),
                },
              ]}
              rows={runs ?? []}
              rowKey={(r) => r.id}
              isLoading={runs === null}
            />
          </div>
        ))}
    </main>
  );
}
