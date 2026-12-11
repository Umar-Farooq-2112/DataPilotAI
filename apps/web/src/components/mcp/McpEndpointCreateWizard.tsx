"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import {
  createSchemaSnapshot,
  getLatestSchemaSnapshot,
  listConnections,
  type ConnectionOut,
  type SchemaSnapshotOut,
} from "@/lib/api-client/connections";
import {
  ApiError,
  createMcpEndpoint,
  draftMcpEndpointTools,
  type McpEndpointCreateResponse,
  type ToolIn,
} from "@/lib/api-client/mcp";
import {
  Button,
  Card,
  ErrorState,
  FormField,
  Input,
  PageHeader,
  Select,
  StatusRow,
  Textarea,
} from "@/src/components/ui";
import {
  AnalysisGateNotice,
  analysisGateCode,
  type AnalysisGateCode,
} from "./AnalysisGateNotice";
import { DeleteAcknowledgement, deletesData, stepsForSave } from "./ToolEffects";
import {
  ToolDraftReview,
  draftToolsFromResponse,
  type ToolDraft,
} from "./ToolDraftReview";

interface TableOption {
  key: string;
  rowCount: number | null;
}

type Step = "connection" | "tables" | "prompt" | "draftReview" | "options" | "review";

const STEPS: Step[] = ["connection", "tables", "prompt", "options", "review"];

// Drafting (especially across several tables) can take anywhere from several seconds to a few
// minutes - there's no real progress feed from the backend (it's one request, not a run with
// steps), so this is a simulated checklist: it advances on a timer and holds on the last stage
// until the request actually resolves, rather than claiming false precision.
const DRAFT_STAGES = [
  "Reading the connection's schema",
  "Drafting CRUD tools for each table",
  "Validating generated SQL against your schema",
  "Finishing up",
];

function DraftingStatus() {
  const [stageIndex, setStageIndex] = useState(0);
  const [elapsedS, setElapsedS] = useState(0);

  useEffect(() => {
    const stageTimer = setInterval(() => {
      setStageIndex((i) => Math.min(i + 1, DRAFT_STAGES.length - 1));
    }, 4000);
    const clock = setInterval(() => setElapsedS((s) => s + 1), 1000);
    return () => {
      clearInterval(stageTimer);
      clearInterval(clock);
    };
  }, []);

  return (
    <Card className="space-y-1 bg-surface-muted">
      {DRAFT_STAGES.map((label, i) => (
        <StatusRow
          key={label}
          label={label}
          tone={i < stageIndex ? "done" : i === stageIndex ? "live" : "pending"}
          trailing={i < stageIndex ? "Done" : i === stageIndex ? `${elapsedS}s` : ""}
        />
      ))}
      <p className="pt-1 text-xs text-muted-foreground">
        This can take a few minutes for several tables - the page will move on automatically when
        it's done. Nothing is created yet; you'll review every drafted tool first.
      </p>
    </Card>
  );
}

function CopyField({ label, value }: { label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div>
      <p className="text-xs font-medium text-muted-foreground">{label}</p>
      <div className="mt-1 flex items-center gap-2">
        <code className="flex-1 overflow-x-auto rounded-lg border border-border bg-surface-muted px-3 py-2 text-xs text-foreground">
          {value}
        </code>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={async () => {
            try {
              await navigator.clipboard.writeText(value);
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            } catch {
              // Clipboard access can be denied; the button simply stays "Copy".
            }
          }}
        >
          {copied ? "Copied" : "Copy"}
        </Button>
      </div>
    </div>
  );
}

/** SPEC-016 R15 / SPEC-017 R6: the MCP endpoint create flow - pick connection, pick tables
 * (optional, selectable in bulk), optionally describe tools in a prompt and review the AI draft,
 * then options, review/create - ending in a one-time reveal of the endpoint's url and bearer
 * token. A user who ignores the prompt step gets the original table-only flow unchanged. */
export function McpEndpointCreateWizard() {
  const router = useRouter();
  const [step, setStep] = useState<Step>("connection");
  const [connections, setConnections] = useState<ConnectionOut[] | null>(null);
  const [connectionId, setConnectionId] = useState("");
  const [tableOptions, setTableOptions] = useState<TableOption[] | null>(null);
  const [tablesError, setTablesError] = useState<string | null>(null);
  const [selectedTables, setSelectedTables] = useState<Set<string>>(new Set());
  const [includeQueryTool, setIncludeQueryTool] = useState(false);
  const [rateLimit, setRateLimit] = useState("");
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [created, setCreated] = useState<McpEndpointCreateResponse | null>(null);
  //: SPEC-018 R6: set when create/draft is blocked by the analysis gate (shown instead of the error).
  const [analysisGate, setAnalysisGate] = useState<AnalysisGateCode | null>(null);

  const [prompt, setPrompt] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  const [draftTools, setDraftTools] = useState<ToolDraft[]>([]);
  const [draftFailed, setDraftFailed] = useState<
    { intent: string; error: string }[]
  >([]);
  const [draftTablesUsed, setDraftTablesUsed] = useState<string[]>([]);
  const [ackedFor, setAckedFor] = useState<string | null>(null);

  useEffect(() => {
    listConnections()
      .then((data) => {
        setConnections(data);
        if (data.length > 0) setConnectionId((id) => id || data[0].id);
      })
      .catch(() => setConnections([]));
  }, []);

  async function loadTables() {
    if (!connectionId) return;
    setTablesError(null);
    setTableOptions(null);
    try {
      let snapshot: SchemaSnapshotOut;
      try {
        snapshot = await getLatestSchemaSnapshot(connectionId);
      } catch {
        snapshot = await createSchemaSnapshot(connectionId);
      }
      const tables =
        (snapshot.snapshot?.tables as Array<{
          schema_name: string;
          name: string;
          estimated_row_count: number | null;
        }>) ?? [];
      setTableOptions(
        tables.map((t) => ({
          key: `${t.schema_name}.${t.name}`,
          rowCount: t.estimated_row_count,
        })),
      );
    } catch (err) {
      setTablesError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  function toggleTable(key: string) {
    setSelectedTables((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function selectAllTables() {
    setSelectedTables(new Set((tableOptions ?? []).map((t) => t.key)));
  }

  function deselectAllTables() {
    setSelectedTables(new Set());
  }

  const selectedConnection = useMemo(
    () => connections?.find((c) => c.id === connectionId) ?? null,
    [connections, connectionId],
  );

  async function handleCreate() {
    setCreating(true);
    setCreateError(null);
    setAnalysisGate(null);
    try {
      const response = await createMcpEndpoint({
        connection_id: connectionId,
        name: name || `${selectedConnection?.name ?? "Connection"} MCP endpoint`,
        tables: Array.from(selectedTables),
        include_query_tool: includeQueryTool,
        acknowledge_write_tools: false,
        rate_limit_per_min: rateLimit ? Number(rateLimit) : undefined,
      });
      setCreated(response);
    } catch (err) {
      setAnalysisGate(analysisGateCode(err));
      setCreateError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setCreating(false);
    }
  }

  async function handleDraft() {
    if (!prompt.trim()) return;
    setDrafting(true);
    setDraftError(null);
    setAnalysisGate(null);
    try {
      const response = await draftMcpEndpointTools({
        connection_id: connectionId,
        tables: Array.from(selectedTables),
        prompt,
      });
      setDraftTools(draftToolsFromResponse(response.tools));
      setDraftFailed(response.failed);
      setDraftTablesUsed(response.tables_used);
      setStep("draftReview");
    } catch (err) {
      setAnalysisGate(analysisGateCode(err));
      setDraftError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setDrafting(false);
    }
  }

  const needsDeleteAck = deletesData(draftTools.filter((t) => t.included));
  // The acknowledgement is tied to the exact set of included delete tools, so changing it re-prompts.
  const deleteKey = draftTools
    .filter((t) => t.included && deletesData([t]))
    .map((t) => t.name)
    .join("|");
  const deleteAcknowledged = ackedFor === deleteKey;

  async function handleCreateFromDraft() {
    setCreating(true);
    setCreateError(null);
    setAnalysisGate(null);
    try {
      const included = draftTools.filter((t) => t.included);
      const tools: ToolIn[] = included.map((t) => ({
        name: t.name,
        description: t.description,
        sql: t.sql,
        params_schema: t.params_schema,
        columns: t.columns,
        write_policy: t.write_policy,
        kind: t.kind as "read" | "write",
        ...stepsForSave(t),
      }));
      const tables = Array.from(
        new Set([...selectedTables, ...draftTablesUsed]),
      );
      const response = await createMcpEndpoint({
        connection_id: connectionId,
        name: name || `${selectedConnection?.name ?? "Connection"} MCP endpoint`,
        tables,
        tools,
        include_query_tool: false,
        acknowledge_write_tools: tools.some((t) => t.kind === "write"),
        ...(needsDeleteAck && deleteAcknowledged ? { acknowledge_delete_tools: true } : {}),
        rate_limit_per_min: rateLimit ? Number(rateLimit) : undefined,
      });
      setCreated(response);
    } catch (err) {
      setAnalysisGate(analysisGateCode(err));
      setCreateError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setCreating(false);
    }
  }

  if (created) {
    return (
      <>
        <PageHeader title="Endpoint created" />
        <Card className="max-w-xl space-y-4">
          <div
            role="alert"
            className="rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-warning"
          >
            This token is shown only once. Copy it now - it cannot be retrieved again, only
            rotated.
          </div>
          <CopyField label="URL" value={created.url} />
          <CopyField label="Bearer token" value={created.token} />
          <Button onClick={() => router.push(`/mcp-endpoints/${created.id}`)}>
            Done - go to endpoint
          </Button>
        </Card>
      </>
    );
  }

  const stepIndex = STEPS.indexOf(step);
  const stepDescription =
    step === "draftReview"
      ? "Reviewing AI-drafted tools"
      : `Step ${stepIndex + 1} of ${STEPS.length}`;

  return (
    <>
      <PageHeader title="New MCP endpoint" description={stepDescription} />

      {step === "connection" ? (
        <Card className="max-w-xl space-y-4">
          <FormField label="Connection">
            <Select
              value={connectionId}
              onChange={(e) => {
                setConnectionId(e.target.value);
                setAnalysisGate(null);
              }}
            >
              {(connections ?? []).map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField label="Name" hint="Shown in the endpoints list.">
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={selectedConnection ? `${selectedConnection.name} MCP endpoint` : ""}
            />
          </FormField>
          <Button
            disabled={!connectionId}
            onClick={() => {
              setStep("tables");
              loadTables();
            }}
          >
            Next: pick tables
          </Button>
        </Card>
      ) : null}

      {step === "tables" ? (
        <Card className="max-w-xl space-y-4">
          <p className="text-xs text-muted-foreground">
            Table selection is optional - skip it and describe what you want in the next step
            instead; the system will figure out relevant tables from your prompt.
          </p>
          {tablesError ? (
            <ErrorState description={tablesError} onRetry={loadTables} />
          ) : tableOptions === null ? (
            <p className="text-sm text-muted-foreground">Loading tables...</p>
          ) : (
            <>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={tableOptions.length === 0}
                  onClick={selectAllTables}
                >
                  Select all
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={selectedTables.size === 0}
                  onClick={deselectAllTables}
                >
                  Deselect all
                </Button>
              </div>
              <div className="max-h-80 space-y-1 overflow-y-auto">
                {tableOptions.map((t) => (
                  <label
                    key={t.key}
                    className="flex items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-surface-muted"
                  >
                    <span className="flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={selectedTables.has(t.key)}
                        onChange={() => toggleTable(t.key)}
                      />
                      {t.key}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      ~{t.rowCount ?? 0} rows
                    </span>
                  </label>
                ))}
                {tableOptions.length === 0 ? (
                  <p className="text-sm text-muted-foreground">No tables found.</p>
                ) : null}
              </div>
            </>
          )}
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setStep("connection")}>
              Back
            </Button>
            <Button onClick={() => setStep("prompt")}>
              {selectedTables.size === 0 ? "Skip - let AI pick tables" : "Next: describe tools"}
            </Button>
          </div>
        </Card>
      ) : null}

      {step === "prompt" ? (
        <Card className="max-w-xl space-y-4">
          <FormField
            label="Describe what you want this MCP server's tools to do"
            hint="Optional. Table selection above is optional too - leave this blank to skip straight to the table-based options, or describe tools in plain English and the system will draft them (choosing relevant tables itself if you didn't pick any)."
          >
            <Textarea
              className="h-32 text-sm"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="e.g. a tool that finds overdue orders and one that marks an order shipped"
            />
          </FormField>
          {drafting ? (
            <DraftingStatus />
          ) : analysisGate ? (
            <AnalysisGateNotice code={analysisGate} connectionId={connectionId} />
          ) : draftError ? (
            <p role="alert" className="text-sm text-danger">
              {draftError}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button variant="secondary" disabled={drafting} onClick={() => setStep("tables")}>
              Back
            </Button>
            <Button variant="secondary" disabled={drafting} onClick={() => setStep("options")}>
              Skip - use selected tables only
            </Button>
            <Button disabled={!prompt.trim() || drafting} loading={drafting} onClick={handleDraft}>
              Draft tools with AI
            </Button>
          </div>
        </Card>
      ) : null}

      {step === "draftReview" ? (
        <Card className="max-w-xl space-y-4">
          <ToolDraftReview value={draftTools} onChange={setDraftTools} failed={draftFailed} />
          {analysisGate ? (
            <AnalysisGateNotice code={analysisGate} connectionId={connectionId} />
          ) : createError ? (
            <p role="alert" className="text-sm text-danger">
              {createError}
            </p>
          ) : null}
          {needsDeleteAck ? (
            <DeleteAcknowledgement checked={deleteAcknowledged} onChange={(c) => setAckedFor(c ? deleteKey : null)} />
          ) : null}
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setStep("prompt")}>
              Back
            </Button>
            <Button
              disabled={creating || (needsDeleteAck && !deleteAcknowledged)}
              onClick={handleCreateFromDraft}
            >
              {creating ? "Creating..." : "Create endpoint"}
            </Button>
          </div>
        </Card>
      ) : null}

      {step === "options" ? (
        <Card className="max-w-xl space-y-4">
          <label className="flex items-center gap-2 text-sm text-foreground">
            <input
              type="checkbox"
              checked={includeQueryTool}
              onChange={(e) => setIncludeQueryTool(e.target.checked)}
            />
            Include the opt-in <code>run_read_query</code> tool
          </label>
          <FormField
            label="Rate limit per minute"
            hint="Leave blank to use the platform default."
          >
            <Input
              type="number"
              min={1}
              max={6000}
              value={rateLimit}
              onChange={(e) => setRateLimit(e.target.value)}
            />
          </FormField>
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setStep("prompt")}>
              Back
            </Button>
            <Button onClick={() => setStep("review")}>Next: review</Button>
          </div>
        </Card>
      ) : null}

      {step === "review" ? (
        <Card className="max-w-xl space-y-4">
          <dl className="space-y-2 text-sm">
            <div>
              <dt className="text-xs font-medium text-muted-foreground">Connection</dt>
              <dd>{selectedConnection?.name ?? connectionId}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-muted-foreground">Tables</dt>
              <dd>{Array.from(selectedTables).join(", ")}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-muted-foreground">Query tool</dt>
              <dd>{includeQueryTool ? "Included" : "Not included"}</dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-muted-foreground">Rate limit</dt>
              <dd>{rateLimit || "Default"}</dd>
            </div>
          </dl>
          {analysisGate ? (
            <AnalysisGateNotice code={analysisGate} connectionId={connectionId} />
          ) : createError ? (
            <p role="alert" className="text-sm text-danger">
              {createError}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button variant="secondary" onClick={() => setStep("options")}>
              Back
            </Button>
            <Button disabled={creating} onClick={handleCreate}>
              {creating ? "Creating..." : "Create endpoint"}
            </Button>
          </div>
        </Card>
      ) : null}
    </>
  );
}
