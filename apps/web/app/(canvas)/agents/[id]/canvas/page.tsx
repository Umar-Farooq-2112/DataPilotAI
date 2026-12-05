"use client";

import Link from "next/link";
import { use, useEffect, useMemo, useState } from "react";

import {
  AgentOut,
  ApiError,
  ValidateResponse,
  getAgent,
  pauseAgent,
  publishAgent,
  resumeAgent,
  updateAgentWorkflow,
  validateWorkflow,
} from "@/lib/api-client/agents";
import { listNodes, NodeCatalogEntry } from "@/lib/api-client/nodes";
import { getRun, type RunDetailOut, type StepOut } from "@/lib/api-client/runs";
import { useMe } from "@/src/api/hooks";
import { RunsDrawer } from "@/src/components/canvas/RunsDrawer";
import { SettingsDrawer } from "@/src/components/canvas/SettingsDrawer";
import { StepPanel } from "@/src/components/canvas/StepPanel";
import { WorkflowCanvas } from "@/src/components/canvas/WorkflowCanvas";
import { Badge, type BadgeTone, Button } from "@/src/components/ui";
import type { WorkflowDefinition } from "@/src/lib/workflow/types";

const STATUS_TONE: Record<string, BadgeTone> = {
  live: "success",
  draft: "neutral",
  paused: "warning",
};

/** Picks the step to represent each node id for the execution overlay (R14): a node can have run
 * more than once in a single run (retries bump `attempt`; fan-out nodes bump `item_index`), so
 * this keeps the highest-attempt, most-recently-started step per node as "the" status shown. */
function latestStepPerNode(steps: StepOut[]): Map<string, StepOut> {
  const byNode = new Map<string, StepOut>();
  for (const step of steps) {
    const current = byNode.get(step.node_id);
    if (
      !current ||
      step.attempt > current.attempt ||
      (step.attempt === current.attempt &&
        (step.started_at ?? "") > (current.started_at ?? ""))
    ) {
      byNode.set(step.node_id, step);
    }
  }
  return byNode;
}

/**
 * SPEC-016 R12/R14: the full-viewport, n8n-style canvas route — a sibling of the `(app)` route
 * group (see `app/(canvas)/layout.tsx`) so it renders without `AppShell`'s sidebar/top bar.
 * Fetches the agent and node catalog exactly the way `(app)/agents/[id]/page.tsx` does, and
 * saves/validates through the same `updateAgentWorkflow`/`validateWorkflow` calls, so edits here
 * and edits made in that page's JSON tab are both just edits to the same backend `definition`
 * (AC10). R14 adds the settings and debug/runs drawers as overlays over the canvas, replacing the
 * old Overview tab as this page's primary surface.
 */
export default function AgentCanvasPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  // Sidebar's useMe() call is what populates the in-memory CSRF token (src/api/csrf.ts) on every
  // other route via AppShell; this route intentionally renders without AppShell (R12), so without
  // this it never gets a CSRF token and every mutating call here 403s with `csrf_failed`.
  useMe();
  const [agent, setAgent] = useState<AgentOut | null>(null);
  const [definition, setDefinition] = useState<WorkflowDefinition | null>(null);
  const [catalog, setCatalog] = useState<NodeCatalogEntry[]>([]);
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [validating, setValidating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saveMessage, setSaveMessage] = useState<string | null>(null);

  const [settingsOpen, setSettingsOpen] = useState(false);
  const [debugOpen, setDebugOpen] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [runDetail, setRunDetail] = useState<RunDetailOut | null>(null);
  const [selectedStep, setSelectedStep] = useState<StepOut | null>(null);

  useEffect(() => {
    getAgent(id)
      .then((a) => {
        setAgent(a);
        if (a.current_workflow) {
          setDefinition(a.current_workflow.definition as WorkflowDefinition);
        }
      })
      .catch((err) => setError(err instanceof Error ? err.message : "failed to load agent"));
  }, [id]);

  useEffect(() => {
    listNodes()
      .then(setCatalog)
      .catch(() => undefined);
  }, []);

  // Same debounced validator the JSON/canvas tabs on the agent detail page already use (R6).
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

  // R14: selecting a run in the debug drawer fetches its steps so the canvas can overlay status.
  // Clearing the selection (`handleSelectRun`) resets `runDetail`/`selectedStep` at the same time
  // instead of from here, so this effect only ever does the fetch — no synchronous setState.
  useEffect(() => {
    if (!selectedRunId) return;
    getRun(selectedRunId)
      .then(setRunDetail)
      .catch(() => setRunDetail(null));
  }, [selectedRunId]);

  function handleSelectRun(runId: string | null) {
    setSelectedRunId(runId);
    if (!runId) {
      setRunDetail(null);
      setSelectedStep(null);
    }
  }

  const nodeStatusMap = useMemo(() => {
    if (!runDetail) return undefined;
    const byNode = latestStepPerNode(runDetail.steps);
    const statuses = new Map<string, string>();
    for (const [nodeId, step] of byNode) statuses.set(nodeId, step.status);
    return statuses;
  }, [runDetail]);

  function handleExecutionNodeClick(nodeId: string) {
    if (!runDetail) return;
    const byNode = latestStepPerNode(runDetail.steps);
    const step = byNode.get(nodeId);
    setSelectedStep(step ?? null);
  }

  async function handleSave() {
    if (!definition) return;
    setError(null);
    setSaveMessage(null);
    try {
      const workflow = await updateAgentWorkflow(id, { definition });
      setSaveMessage(`Saved draft v${workflow.version}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  async function handleAgentAction(action: () => Promise<AgentOut>) {
    setError(null);
    try {
      setAgent(await action());
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  return (
    <div className="flex h-screen w-screen flex-col bg-background">
      <header className="flex shrink-0 items-center justify-between gap-4 border-b border-border bg-surface px-4 py-2.5">
        <div className="flex min-w-0 items-center gap-3">
          <Link
            href={`/agents/${id}`}
            className="text-sm text-muted-foreground hover:text-foreground"
            data-testid="canvas-back-link"
          >
            ← Back
          </Link>
          <h1 className="truncate text-sm font-semibold text-foreground">
            {agent?.name ?? "Loading…"}
          </h1>
          {agent && <Badge tone={STATUS_TONE[agent.status] ?? "neutral"}>{agent.status}</Badge>}
        </div>
        <div className="flex items-center gap-3">
          {error && <span className="text-xs text-danger">{error}</span>}
          {!error && validating && (
            <span className="text-xs text-muted-foreground">Validating…</span>
          )}
          {!error && !validating && validation && (
            <Badge tone={validation.valid ? "success" : "danger"}>
              {validation.valid ? "Valid" : `${validation.errors.length} error(s)`}
            </Badge>
          )}
          {saveMessage && <span className="text-xs text-success">{saveMessage}</span>}
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setDebugOpen((v) => !v)}
            data-testid="open-debug-drawer"
          >
            Debug
          </Button>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => setSettingsOpen((v) => !v)}
            data-testid="open-settings-drawer"
          >
            Settings
          </Button>
          <Button size="sm" onClick={handleSave} disabled={!definition}>
            Save draft
          </Button>
        </div>
      </header>

      <div className="relative min-h-0 flex-1">
        {definition ? (
          <WorkflowCanvas
            definition={definition}
            onChange={setDefinition}
            catalog={catalog}
            validation={validation}
            nodeStatuses={nodeStatusMap}
            onExecutionNodeClick={selectedRunId ? handleExecutionNodeClick : undefined}
            suppressInspector={settingsOpen}
          />
        ) : (
          <p className="p-6 text-sm text-muted-foreground">
            {error ? null : "Loading workflow…"}
          </p>
        )}

        {debugOpen && (
          <RunsDrawer
            agentId={id}
            selectedRunId={selectedRunId}
            onSelectRun={handleSelectRun}
            onClose={() => setDebugOpen(false)}
          />
        )}

        {selectedStep && (
          <StepPanel key={selectedStep.id} step={selectedStep} onClose={() => setSelectedStep(null)} />
        )}

        {settingsOpen && agent && !selectedStep && (
          <SettingsDrawer
            agentId={id}
            agent={agent}
            onClose={() => setSettingsOpen(false)}
            onPublish={() => handleAgentAction(() => publishAgent(id))}
            onPause={() => handleAgentAction(() => pauseAgent(id))}
            onResume={() => handleAgentAction(() => resumeAgent(id))}
          />
        )}
      </div>
    </div>
  );
}
