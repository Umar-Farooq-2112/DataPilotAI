"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";

import {
  ApiError,
  deleteMcpEndpoint,
  draftMcpEndpointTools,
  getMcpEndpoint,
  listMcpCalls,
  patchMcpEndpoint,
  removeEndpointWebhook,
  removeToolWebhook,
  rotateMcpEndpointToken,
  setEndpointWebhook,
  setToolWebhook,
  testCallMcpEndpoint,
  type McpCallOut,
  type McpDraftToolFailure,
  type McpEndpointDetailOut,
  type ToolIn,
  type ToolOut,
  type ToolWebhookIn,
} from "@/lib/api-client/mcp";
import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  ErrorState,
  Input,
  JsonViewer,
  PageHeader,
  Select,
  Skeleton,
  StatusRow,
  Table,
  Textarea,
  type StatusRowTone,
} from "@/src/components/ui";
import {
  AnalysisGateNotice,
  analysisGateCode,
  type AnalysisGateCode,
} from "./AnalysisGateNotice";
import {
  ToolDraftReview,
  deletionsFromResponse,
  draftToolsFromResponse,
  type DeletionDraft,
  type ToolDraft,
} from "./ToolDraftReview";
import {
  DeleteAcknowledgement,
  ToolEffectBadges,
  ToolStatements,
  deletesData,
  isMultiStatement,
  stepsForSave,
} from "./ToolEffects";
import { WebhookConfigDialog } from "./WebhookConfigDialog";

function toolOutToToolIn(tool: ToolOut, overrides: Partial<ToolIn> = {}): ToolIn {
  return {
    name: tool.name,
    description: tool.description,
    sql: tool.sql,
    params_schema: tool.params_schema,
    columns: tool.columns,
    write_policy: tool.write_policy,
    kind: tool.kind as "read" | "write",
    ...stepsForSave(tool),
    ...overrides,
  };
}

const CALL_STATUS_TONE: Record<string, StatusRowTone> = {
  ok: "done",
  error: "cancelled",
  blocked: "cancelled",
  rate_limited: "warning",
  pending_approval: "pending",
};

function CopyUrl({ url }: { url: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="flex items-center gap-2">
      <code className="overflow-x-auto rounded-lg border border-border bg-surface-muted px-3 py-2 text-xs text-foreground">
        {url}
      </code>
      <Button
        type="button"
        variant="secondary"
        size="sm"
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(url);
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
  );
}

function ToolCard({
  tool,
  onToggle,
  onDescriptionChange,
  onSqlSave,
  onTest,
  onOpenWebhook,
}: {
  tool: ToolOut;
  onToggle: (name: string, enabled: boolean) => void;
  onDescriptionChange: (name: string, description: string) => void;
  onSqlSave: (tool: ToolOut, sql: string, acknowledgeDelete: boolean) => void;
  onTest: (name: string) => void;
  onOpenWebhook: (name: string) => void;
}) {
  const [description, setDescription] = useState(tool.description);
  const [editingSql, setEditingSql] = useState(false);
  const [sqlDraft, setSqlDraft] = useState(tool.sql);
  const [deleteAck, setDeleteAck] = useState(false);
  const needsDeleteAck =
    !!tool.effects?.kinds.includes("delete") || /^\s*delete\b/i.test(sqlDraft);
  return (
    <Card>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <code className="text-sm font-semibold text-foreground">{tool.name}</code>
            <Badge tone={tool.kind === "write" ? "primary" : "neutral"}>{tool.kind}</Badge>
            <ToolEffectBadges effects={tool.effects} />
            {tool.warnings && tool.warnings.length > 0 ? (
              <Badge tone="warning">{tool.warnings.length} warning{tool.warnings.length > 1 ? "s" : ""}</Badge>
            ) : null}
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Tables: {tool.tables.join(", ") || "-"}
          </p>
        </div>
        <label className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
          <input
            type="checkbox"
            checked={tool.enabled}
            onChange={(e) => onToggle(tool.name, e.target.checked)}
          />
          Enabled
        </label>
      </div>

      <div className="mt-3">
        <Textarea
          value={description}
          onChange={(e) => setDescription(e.target.value)}
          onBlur={() => {
            if (description !== tool.description) onDescriptionChange(tool.name, description);
          }}
          className="min-h-12 text-xs"
        />
      </div>

      <dl className="mt-3 grid grid-cols-2 gap-2 text-xs">
        {tool.kind === "read" ? (
          <>
            <div>
              <dt className="text-muted-foreground">Max rows</dt>
              <dd className="text-foreground">{tool.max_rows}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Columns</dt>
              <dd className="text-foreground">{tool.columns.join(", ") || "-"}</dd>
            </div>
          </>
        ) : (
          <div>
            <dt className="text-muted-foreground">Write policy</dt>
            <dd className="text-foreground">{tool.write_policy}</dd>
          </div>
        )}
      </dl>

      {tool.warnings && tool.warnings.length > 0 ? (
        <div className="mt-3 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
          {tool.warnings.map((w, i) => (
            <p key={i}>{w}</p>
          ))}
        </div>
      ) : null}

      {isMultiStatement(tool) ? (
        <div className="mt-3">
          <ToolStatements steps={tool.steps!} />
        </div>
      ) : null}

      <div className="mt-3">
        {editingSql ? (
          <div className="space-y-2">
            <Textarea
              value={sqlDraft}
              onChange={(e) => setSqlDraft(e.target.value)}
              className="min-h-24 font-mono text-xs"
            />
            {needsDeleteAck ? (
              <DeleteAcknowledgement checked={deleteAck} onChange={setDeleteAck} />
            ) : null}
            <div className="flex gap-2">
              <Button
                size="sm"
                variant="secondary"
                onClick={() => {
                  setSqlDraft(tool.sql);
                  setDeleteAck(false);
                  setEditingSql(false);
                }}
              >
                Cancel
              </Button>
              <Button
                size="sm"
                disabled={needsDeleteAck && !deleteAck}
                onClick={() => {
                  onSqlSave(tool, sqlDraft, needsDeleteAck && deleteAck);
                  setDeleteAck(false);
                  setEditingSql(false);
                }}
              >
                Save
              </Button>
            </div>
          </div>
        ) : (
          <div className="flex gap-2">
            {isMultiStatement(tool) ? null : (
              <Button size="sm" variant="secondary" onClick={() => setEditingSql(true)}>
                Edit SQL
              </Button>
            )}
            <Button size="sm" variant="secondary" onClick={() => onTest(tool.name)}>
              Try this tool
            </Button>
            <Button size="sm" variant="secondary" onClick={() => onOpenWebhook(tool.name)}>
              {tool.webhook ? "Webhook (on)" : "Webhook"}
            </Button>
          </div>
        )}
      </div>
    </Card>
  );
}

/** SPEC-016 R15: the MCP endpoint detail page - header controls, read/write tool presentation,
 * the "Try it" test-call console, and the paginated calls log. */
export function McpEndpointDetail({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const detailQuery = useQuery({
    queryKey: ["mcp-endpoint", id],
    queryFn: () => getMcpEndpoint(id),
  });

  const [actionError, setActionError] = useState<string | null>(null);
  const [rateLimitDraft, setRateLimitDraft] = useState<string | null>(null);
  const [confirmRotate, setConfirmRotate] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [rotatedToken, setRotatedToken] = useState<string | null>(null);

  const [callsBefore, setCallsBefore] = useState<string[]>([]);
  const callsQuery = useQuery({
    queryKey: ["mcp-endpoint", id, "calls", callsBefore.at(-1) ?? null],
    queryFn: () => listMcpCalls(id, { before_id: callsBefore.at(-1) }),
  });

  const [testTool, setTestTool] = useState("");
  const [testArgs, setTestArgs] = useState("{}");
  const [testRunning, setTestRunning] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<Awaited<ReturnType<typeof testCallMcpEndpoint>> | null>(
    null,
  );
  const [testRequest, setTestRequest] = useState<{ tool: string; arguments: unknown } | null>(
    null,
  );

  const [promptEditorOpen, setPromptEditorOpen] = useState(false);
  const [editPrompt, setEditPrompt] = useState("");
  const [drafting, setDrafting] = useState(false);
  const [draftError, setDraftError] = useState<string | null>(null);
  //: SPEC-018 R6: set when draft-tools is blocked by the analysis gate (shown instead of the error).
  const [analysisGate, setAnalysisGate] = useState<AnalysisGateCode | null>(null);
  const [draftTools, setDraftTools] = useState<ToolDraft[] | null>(null);
  const [draftDeletions, setDraftDeletions] = useState<DeletionDraft[]>([]);
  const [draftMessage, setDraftMessage] = useState<string | null>(null);
  const [draftFailed, setDraftFailed] = useState<McpDraftToolFailure[]>([]);
  const [applyingDraft, setApplyingDraft] = useState(false);
  const [deleteAcknowledged, setDeleteAcknowledged] = useState(false);

  //: `null` = closed, `"endpoint"` = the endpoint-level webhook dialog, otherwise a tool name.
  const [webhookDialogFor, setWebhookDialogFor] = useState<string | null>(null);
  const [webhookSaving, setWebhookSaving] = useState(false);
  const [webhookRemoving, setWebhookRemoving] = useState(false);
  const [webhookError, setWebhookError] = useState<string | null>(null);

  function invalidate() {
    queryClient.invalidateQueries({ queryKey: ["mcp-endpoint", id] });
  }

  async function handlePatch(body: Parameters<typeof patchMcpEndpoint>[1]) {
    setActionError(null);
    try {
      await patchMcpEndpoint(id, body);
      invalidate();
    } catch (err) {
      setActionError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  function handleSqlSave(tool: ToolOut, sql: string, acknowledgeDelete: boolean) {
    handlePatch({
      tools: [toolOutToToolIn(tool, { sql })],
      ...(acknowledgeDelete ? { acknowledge_delete_tools: true } : {}),
    });
  }

  async function handleDraftWithPrompt(connectionId: string) {
    if (!editPrompt.trim()) return;
    setDrafting(true);
    setDraftError(null);
    setAnalysisGate(null);
    try {
      const response = await draftMcpEndpointTools({
        connection_id: connectionId,
        prompt: editPrompt,
        existing_endpoint_id: id,
      });
      setDraftTools(draftToolsFromResponse(response.tools));
      setDraftDeletions(deletionsFromResponse(response.deletions ?? []));
      setDraftMessage(response.message || null);
      setDraftFailed(response.failed);
    } catch (err) {
      setAnalysisGate(analysisGateCode(err));
      setDraftError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setDrafting(false);
    }
  }

  const draftNeedsDeleteAck = deletesData((draftTools ?? []).filter((t) => t.included));

  async function handleApplyDraft() {
    if (!draftTools) return;
    setApplyingDraft(true);
    setActionError(null);
    try {
      const tools = draftTools.filter((t) => t.included).map((t) => toolOutToToolIn(t));
      const remove_tools = draftDeletions.filter((d) => d.included).map((d) => d.name);
      await patchMcpEndpoint(id, {
        tools,
        ...(remove_tools.length > 0 ? { remove_tools } : {}),
        ...(draftNeedsDeleteAck && deleteAcknowledged ? { acknowledge_delete_tools: true } : {}),
      });
      invalidate();
      setDraftTools(null);
      setDraftDeletions([]);
      setDraftMessage(null);
      setDraftFailed([]);
      setDeleteAcknowledged(false);
      setEditPrompt("");
      setPromptEditorOpen(false);
    } catch (err) {
      setActionError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setApplyingDraft(false);
    }
  }

  function buildExportJson(endpoint: McpEndpointDetailOut) {
    // SPEC-017 R8: only this already-loaded, already-tokenless shape - never the bearer token.
    return JSON.stringify(
      {
        id: endpoint.id,
        name: endpoint.name,
        url: endpoint.url,
        rate_limit_per_min: endpoint.rate_limit_per_min,
        tools: endpoint.tools,
      },
      null,
      2,
    );
  }

  async function handleCopyJson(endpoint: McpEndpointDetailOut) {
    try {
      await navigator.clipboard.writeText(buildExportJson(endpoint));
    } catch {
      // Clipboard access can be denied; there is nothing more to do here.
    }
  }

  function handleDownloadJson(endpoint: McpEndpointDetailOut) {
    const blob = new Blob([buildExportJson(endpoint)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${endpoint.id}.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleRotate() {
    setConfirmRotate(false);
    setActionError(null);
    try {
      const { token } = await rotateMcpEndpointToken(id);
      setRotatedToken(token);
    } catch (err) {
      setActionError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  async function handleDelete() {
    setConfirmDelete(false);
    setActionError(null);
    try {
      await deleteMcpEndpoint(id);
      router.push("/mcp-endpoints");
    } catch (err) {
      setActionError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    }
  }

  function handleTestThisTool(name: string) {
    setTestTool(name);
    setTestResult(null);
    setTestError(null);
    document.getElementById("try-it-card")?.scrollIntoView?.({ behavior: "smooth", block: "start" });
  }

  async function handleSaveWebhook(config: ToolWebhookIn) {
    if (webhookDialogFor === null) return;
    setWebhookSaving(true);
    setWebhookError(null);
    try {
      if (webhookDialogFor === "endpoint") {
        await setEndpointWebhook(id, config);
      } else {
        await setToolWebhook(id, webhookDialogFor, config);
      }
      invalidate();
      setWebhookDialogFor(null);
    } catch (err) {
      setWebhookError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setWebhookSaving(false);
    }
  }

  async function handleRemoveWebhook() {
    if (webhookDialogFor === null) return;
    setWebhookRemoving(true);
    setWebhookError(null);
    try {
      if (webhookDialogFor === "endpoint") {
        await removeEndpointWebhook(id);
      } else {
        await removeToolWebhook(id, webhookDialogFor);
      }
      invalidate();
      setWebhookDialogFor(null);
    } catch (err) {
      setWebhookError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setWebhookRemoving(false);
    }
  }

  async function handleTestCall() {
    setTestRunning(true);
    setTestError(null);
    setTestResult(null);
    setTestRequest(null);
    try {
      const args = testArgs.trim() ? JSON.parse(testArgs) : {};
      setTestRequest({ tool: testTool, arguments: args });
      const result = await testCallMcpEndpoint(id, { tool: testTool, arguments: args });
      setTestResult(result);
    } catch (err) {
      setTestError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setTestRunning(false);
    }
  }

  if (detailQuery.isLoading) {
    return <Skeleton className="h-96 w-full" />;
  }
  if (detailQuery.isError) {
    return (
      <ErrorState description={detailQuery.error.message} onRetry={() => detailQuery.refetch()} />
    );
  }
  const endpoint = detailQuery.data!;
  const readTools = endpoint.tools.filter((t) => t.kind === "read");
  const writeTools = endpoint.tools.filter((t) => t.kind === "write");

  return (
    <>
      <PageHeader
        title={endpoint.name}
        description={`${endpoint.read_tool_count} read tools · ${endpoint.write_tool_count} write tools`}
        actions={
          <>
            <Badge tone={endpoint.enabled ? "success" : "neutral"}>
              {endpoint.enabled ? "Enabled" : "Disabled"}
            </Badge>
            <Button
              variant="secondary"
              onClick={() => handlePatch({ enabled: !endpoint.enabled })}
            >
              {endpoint.enabled ? "Disable" : "Enable"}
            </Button>
            <Button variant="secondary" onClick={() => setConfirmRotate(true)}>
              Rotate token
            </Button>
            <Button variant="secondary" onClick={() => setPromptEditorOpen((v) => !v)}>
              Edit with AI
            </Button>
            <Button variant="secondary" onClick={() => setWebhookDialogFor("endpoint")}>
              {endpoint.webhook ? "Webhooks (on)" : "Webhooks"}
            </Button>
            <Button variant="secondary" onClick={() => handleCopyJson(endpoint)}>
              Copy tool config (JSON)
            </Button>
            <Button variant="secondary" onClick={() => handleDownloadJson(endpoint)}>
              Download tool config (JSON)
            </Button>
            <Button variant="danger" onClick={() => setConfirmDelete(true)}>
              Delete
            </Button>
          </>
        }
      />

      {promptEditorOpen ? (
        <Card className="mb-6 space-y-3">
          <h2 className="text-sm font-semibold text-foreground">Edit with AI</h2>
          <p className="text-xs text-muted-foreground">
            Describe a change (e.g. &quot;also add a tool that cancels an order&quot;). The AI
            sees this endpoint&apos;s current tools as context and stays within its existing
            tables.
          </p>
          <Textarea
            className="h-28 text-sm"
            value={editPrompt}
            onChange={(e) => setEditPrompt(e.target.value)}
            placeholder="e.g. also add a tool that cancels an order"
          />
          {analysisGate ? (
            <AnalysisGateNotice code={analysisGate} connectionId={endpoint.connection_id} />
          ) : draftError ? (
            <p role="alert" className="text-sm text-danger">
              {draftError}
            </p>
          ) : null}
          <div className="flex gap-2">
            <Button
              variant="secondary"
              onClick={() => {
                setPromptEditorOpen(false);
                setDraftTools(null);
                setDraftDeletions([]);
                setDraftMessage(null);
                setDraftFailed([]);
                setEditPrompt("");
              }}
            >
              Cancel
            </Button>
            <Button
              disabled={!editPrompt.trim() || drafting}
              onClick={() => handleDraftWithPrompt(endpoint.connection_id)}
            >
              {drafting ? "Sending..." : "Send"}
            </Button>
          </div>

          {draftTools ? (
            <div className="space-y-3 border-t border-border pt-3">
              <ToolDraftReview
                value={draftTools}
                onChange={setDraftTools}
                deletions={draftDeletions}
                onDeletionsChange={setDraftDeletions}
                message={draftMessage ?? undefined}
                failed={draftFailed}
              />
              {draftNeedsDeleteAck ? (
                <DeleteAcknowledgement
                  checked={deleteAcknowledged}
                  onChange={setDeleteAcknowledged}
                />
              ) : null}
              {draftTools.length > 0 || draftDeletions.length > 0 ? (
                <Button
                  disabled={applyingDraft || (draftNeedsDeleteAck && !deleteAcknowledged)}
                  onClick={handleApplyDraft}
                >
                  {applyingDraft ? "Applying..." : "Apply changes"}
                </Button>
              ) : null}
            </div>
          ) : null}
        </Card>
      ) : null}

      {actionError ? (
        <p role="alert" className="mb-4 text-sm text-danger">
          {actionError}
        </p>
      ) : null}

      {rotatedToken ? (
        <Card className="mb-6 space-y-2 border-warning/30 bg-warning/5">
          <p role="alert" className="text-sm text-warning">
            New token generated - shown only once. The old token stopped working immediately.
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 overflow-x-auto rounded-lg border border-border bg-surface-muted px-3 py-2 text-xs text-foreground">
              {rotatedToken}
            </code>
            <Button
              variant="secondary"
              size="sm"
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(rotatedToken);
                } catch {
                  // Clipboard access can be denied; copy simply does nothing.
                }
              }}
            >
              Copy
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setRotatedToken(null)}>
              Dismiss
            </Button>
          </div>
        </Card>
      ) : null}

      <Card className="mb-6 space-y-3">
        <CopyUrl url={endpoint.url} />
        <div className="flex items-center gap-2">
          <label className="text-sm text-muted-foreground" htmlFor="rate-limit-input">
            Rate limit (per minute)
          </label>
          <Input
            id="rate-limit-input"
            type="number"
            className="w-28"
            value={rateLimitDraft ?? String(endpoint.rate_limit_per_min)}
            onChange={(e) => setRateLimitDraft(e.target.value)}
          />
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              if (rateLimitDraft) handlePatch({ rate_limit_per_min: Number(rateLimitDraft) });
            }}
          >
            Save
          </Button>
        </div>
      </Card>

      <h2 className="mb-2 text-sm font-semibold text-foreground">Read tools</h2>
      <div className="mb-6 grid gap-3 sm:grid-cols-2">
        {readTools.map((tool) => (
          <ToolCard
            key={tool.name}
            tool={tool}
            onToggle={(name, enabled) => handlePatch({ tool_enabled: { [name]: enabled } })}
            onDescriptionChange={(name, description) =>
              handlePatch({ tool_descriptions: { [name]: description } })
            }
            onSqlSave={handleSqlSave}
            onTest={handleTestThisTool}
            onOpenWebhook={setWebhookDialogFor}
          />
        ))}
        {readTools.length === 0 ? (
          <p className="text-sm text-muted-foreground">No read tools.</p>
        ) : null}
      </div>

      <h2 className="mb-2 text-sm font-semibold text-foreground">Write tools</h2>
      <div className="mb-6 grid gap-3 sm:grid-cols-2">
        {writeTools.map((tool) => (
          <ToolCard
            key={tool.name}
            tool={tool}
            onToggle={(name, enabled) => handlePatch({ tool_enabled: { [name]: enabled } })}
            onDescriptionChange={(name, description) =>
              handlePatch({ tool_descriptions: { [name]: description } })
            }
            onSqlSave={handleSqlSave}
            onTest={handleTestThisTool}
            onOpenWebhook={setWebhookDialogFor}
          />
        ))}
        {writeTools.length === 0 ? (
          <p className="text-sm text-muted-foreground">No write tools.</p>
        ) : null}
      </div>

      <h2 id="try-it-card" className="mb-2 text-sm font-semibold text-foreground">Try it</h2>
      <Card className="mb-6 space-y-3">
        <Select value={testTool} onChange={(e) => setTestTool(e.target.value)}>
          <option value="">Select a tool...</option>
          {endpoint.tools.map((t) => (
            <option key={t.name} value={t.name}>
              {t.name} ({t.kind})
            </option>
          ))}
        </Select>
        <Textarea
          className="h-32 font-mono text-xs"
          value={testArgs}
          onChange={(e) => setTestArgs(e.target.value)}
          placeholder="Arguments as JSON"
        />
        <Button disabled={!testTool || testRunning} onClick={handleTestCall}>
          {testRunning ? "Running..." : "Run"}
        </Button>
        {testError ? (
          <p role="alert" className="text-sm text-danger">
            {testError}
          </p>
        ) : null}
        {testResult ? (
          <div className="space-y-2">
            <StatusRow
              tone={CALL_STATUS_TONE[testResult.status] ?? "neutral"}
              label={`Status: ${testResult.status}`}
              trailing={`${testResult.duration_ms}ms`}
            />
            {testResult.message ? (
              <p className="text-xs text-muted-foreground">{testResult.message}</p>
            ) : null}
            {testResult.error_code ? (
              <p className="text-xs text-danger">Error code: {testResult.error_code}</p>
            ) : null}
            {testResult.rows && testResult.columns ? (
              <Table
                columns={testResult.columns.map((c, colIndex) => ({
                  key: c,
                  header: c,
                  render: (entry: { row: unknown[] }) => JSON.stringify(entry.row[colIndex]),
                }))}
                rows={testResult.rows.map((row, i) => ({ row, i }))}
                rowKey={(entry) => String(entry.i)}
              />
            ) : null}
            {testResult.steps?.map((step) => (
              <p key={step.index} className="text-xs text-foreground">
                Statement {step.index}: {step.status}
                {step.affected_rows != null ? `, ${step.affected_rows} row(s) affected` : ""}
              </p>
            ))}
            {testResult.affected_rows != null ? (
              <p className="text-xs text-foreground">Affected rows: {testResult.affected_rows}</p>
            ) : null}
            {testResult.approval_id ? (
              <p className="text-xs text-foreground">Approval id: {testResult.approval_id}</p>
            ) : null}
            <div>
              <h3 className="mb-1 text-xs font-semibold text-foreground">Raw request/response</h3>
              <JsonViewer data={{ request: testRequest, response: testResult }} />
            </div>
          </div>
        ) : null}
      </Card>

      <h2 className="mb-2 text-sm font-semibold text-foreground">Calls log</h2>
      <Card>
        <Table<McpCallOut>
          columns={[
            { key: "tool", header: "Tool", render: (c) => c.tool },
            { key: "source", header: "Source", render: (c) => c.source },
            {
              key: "status",
              header: "Status",
              render: (c) => (
                <StatusRow
                  tone={CALL_STATUS_TONE[c.status] ?? "neutral"}
                  label={c.status}
                  trailing=""
                />
              ),
            },
            { key: "duration_ms", header: "Duration", render: (c) => `${c.duration_ms}ms` },
            { key: "row_count", header: "Rows", render: (c) => c.row_count ?? "-" },
            { key: "error_code", header: "Error", render: (c) => c.error_code ?? "-" },
            {
              key: "created_at",
              header: "Time",
              render: (c) => new Date(c.created_at).toLocaleString(),
            },
          ]}
          rows={callsQuery.data?.calls ?? []}
          rowKey={(c) => c.id}
          isLoading={callsQuery.isLoading}
          emptyMessage="No calls yet."
        />
        <div className="mt-3 flex gap-2">
          <Button
            variant="secondary"
            size="sm"
            disabled={callsBefore.length === 0}
            onClick={() => setCallsBefore((prev) => prev.slice(0, -1))}
          >
            Newer
          </Button>
          <Button
            variant="secondary"
            size="sm"
            disabled={!callsQuery.data?.next_before_id}
            onClick={() => {
              const next = callsQuery.data?.next_before_id;
              if (next) setCallsBefore((prev) => [...prev, next]);
            }}
          >
            Older
          </Button>
        </div>
      </Card>

      <ConfirmDialog
        open={confirmRotate}
        title="Rotate token?"
        description="The current token will stop working immediately. Any client using it must be updated with the new one."
        confirmLabel="Rotate"
        onConfirm={handleRotate}
        onCancel={() => setConfirmRotate(false)}
      />
      <ConfirmDialog
        open={confirmDelete}
        title="Delete this endpoint?"
        description="This permanently removes the endpoint and its call history. This cannot be undone."
        confirmLabel="Delete"
        destructive
        onConfirm={handleDelete}
        onCancel={() => setConfirmDelete(false)}
      />
      <WebhookConfigDialog
        key={webhookDialogFor ?? "closed"}
        open={webhookDialogFor !== null}
        title={
          webhookDialogFor === "endpoint"
            ? "Webhooks for this endpoint"
            : `Webhook for ${webhookDialogFor ?? ""}`
        }
        existing={
          webhookDialogFor === null
            ? null
            : webhookDialogFor === "endpoint"
              ? (endpoint.webhook ?? null)
              : (endpoint.tools.find((t) => t.name === webhookDialogFor)?.webhook ?? null)
        }
        saving={webhookSaving}
        removing={webhookRemoving}
        error={webhookError}
        onSave={handleSaveWebhook}
        onRemove={handleRemoveWebhook}
        onClose={() => {
          setWebhookDialogFor(null);
          setWebhookError(null);
        }}
      />
    </>
  );
}
