"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ApiError,
  ConnectionCreateRequest,
  ConnectionOut,
  ConnectionUpdateRequest,
  createConnection,
  deleteConnection,
  listConnections,
  testConnection,
  updateConnection,
} from "@/lib/api-client/connections";
import { ProjectOut, listProjects } from "@/lib/api-client/projects";
import {
  KnowledgeMapSummaryOut,
  analyzeConnection,
  getKnowledgeMapSummary,
} from "@/lib/api-client/knowledge-map";
import {
  Badge,
  type BadgeTone,
  Button,
  Card,
  EmptyState,
  ErrorState,
  FormField,
  Input,
  PageHeader,
  PasswordInput,
  Select,
  Table,
} from "@/src/components/ui";

const EMPTY_FORM: ConnectionCreateRequest = {
  project_id: "",
  name: "",
  host: "",
  port: 5432,
  database: "",
  ssl_mode: "disable",
  read_user: "",
  read_password: "",
  write_user: "",
  write_password: "",
  ssl_root_cert: "",
};

const STATUS_TONE: Record<string, BadgeTone> = {
  ready: "success",
  failed: "danger",
  untested: "neutral",
};

const ANALYSIS_LABEL: Record<string, string> = {
  queued: "Queued…",
  running: "Analyzing…",
  succeeded: "Analyzed",
  failed: "Failed",
};

const ANALYSIS_TONE: Record<string, BadgeTone> = {
  queued: "neutral",
  running: "neutral",
  succeeded: "success",
  failed: "danger",
};

const SSL_MODE_HINT: Record<ConnectionCreateRequest["ssl_mode"], string> = {
  disable: "No TLS. Fine for a local/private database, never for one reachable over the internet.",
  require: "TLS required, but the server's certificate isn't verified.",
  "verify-full": "TLS required and the server's certificate is verified against a trusted CA.",
};

const EMPTY_EDIT_FORM: ConnectionUpdateRequest = {
  name: "",
  host: "",
  port: 5432,
  database: "",
  ssl_mode: "disable",
  read_user: "",
  read_password: "",
  write_user: "",
  write_password: "",
  remove_write_login: false,
};

export default function ConnectionsPage() {
  const [connections, setConnections] = useState<ConnectionOut[] | null>(null);
  const [projects, setProjects] = useState<ProjectOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<ConnectionCreateRequest>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editForm, setEditForm] = useState<ConnectionUpdateRequest>(EMPTY_EDIT_FORM);
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [analysis, setAnalysis] = useState<Record<string, KnowledgeMapSummaryOut>>({});
  const [testingId, setTestingId] = useState<string | null>(null);
  const [analyzingId, setAnalyzingId] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);

  async function refresh() {
    try {
      setError(null);
      setConnections(await listConnections());
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to load connections");
    }
  }

  async function loadAnalysisFor(id: string) {
    try {
      const summary = await getKnowledgeMapSummary(id);
      setAnalysis((prev) => ({ ...prev, [id]: summary }));
    } catch {
      // Leave it unset; the column just shows nothing for this row.
    }
  }

  // Backfills the analysis-status column for any connection we haven't fetched it for yet
  // (initial load, and any newly created connection after a refresh).
  useEffect(() => {
    if (!connections) return;
    for (const c of connections) {
      if (c.id in analysis) continue;
      getKnowledgeMapSummary(c.id)
        .then((summary) => setAnalysis((prev) => ({ ...prev, [c.id]: summary })))
        .catch(() => {
          // Leave it unset; the column just shows nothing for this row.
        });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [connections]);

  // While any connection's analysis is queued/running, poll it so the column updates without a
  // manual refresh (same pattern as the connection detail page's analysis tab).
  useEffect(() => {
    const activeIds = Object.entries(analysis)
      .filter(([, s]) => s.last_run_status === "queued" || s.last_run_status === "running")
      .map(([id]) => id);
    if (activeIds.length === 0) return;
    const interval = setInterval(() => {
      activeIds.forEach((id) => {
        void loadAnalysisFor(id);
      });
    }, 4_000);
    return () => clearInterval(interval);
  }, [analysis]);

  async function handleTestRow(id: string) {
    setTestingId(id);
    setRowError(null);
    try {
      await testConnection(id);
      await refresh();
    } catch (err) {
      setRowError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setTestingId(null);
    }
  }

  async function handleReanalyzeRow(id: string) {
    setAnalyzingId(id);
    setRowError(null);
    try {
      await analyzeConnection(id);
    } catch (err) {
      // 409: a run is already queued/running for this connection - same outcome as starting one.
      if (!(err instanceof ApiError && err.status === 409)) {
        setRowError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
      }
    } finally {
      setAnalyzingId(null);
    }
    await loadAnalysisFor(id);
  }

  useEffect(() => {
    let cancelled = false;
    listConnections()
      .then((data) => {
        if (!cancelled) setConnections(data);
      })
      .catch((err) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : "failed to load connections");
      });
    listProjects()
      .then((data) => {
        if (cancelled) return;
        setProjects(data);
        if (data.length > 0) {
          setForm((f) => (f.project_id ? f : { ...f, project_id: data[0].id }));
        }
      })
      .catch((err) => {
        if (!cancelled)
          setError(err instanceof Error ? err.message : "failed to load projects");
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleSave(andTest: boolean) {
    setSaving(true);
    setError(null);
    try {
      const body: ConnectionCreateRequest = {
        ...form,
        write_user: form.write_user || null,
        write_password: form.write_password || null,
        ssl_root_cert: form.ssl_root_cert || null,
      };
      const created = await createConnection(body);
      if (andTest) {
        await testConnection(created.id);
      }
      setShowForm(false);
      setForm({ ...EMPTY_FORM, project_id: projects?.[0]?.id ?? "" });
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setSaving(false);
    }
  }

  function startEdit(c: ConnectionOut) {
    setEditError(null);
    setEditForm({
      name: c.name,
      host: c.host,
      port: c.port,
      database: c.database,
      ssl_mode: c.ssl_mode as ConnectionUpdateRequest["ssl_mode"],
      read_user: "",
      read_password: "",
      write_user: "",
      write_password: "",
      remove_write_login: false,
    });
    setEditingId(c.id);
  }

  async function handleSaveEdit() {
    if (!editingId) return;
    setEditSaving(true);
    setEditError(null);
    try {
      const body: ConnectionUpdateRequest = {
        ...editForm,
        read_user: editForm.read_user || null,
        read_password: editForm.read_password || null,
        write_user: editForm.write_user || null,
        write_password: editForm.write_password || null,
      };
      await updateConnection(editingId, body);
      setEditingId(null);
      await refresh();
    } catch (err) {
      setEditError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setEditSaving(false);
    }
  }

  async function handleDelete(id: string) {
    setDeleteError(null);
    try {
      await deleteConnection(id);
      setConfirmDeleteId(null);
      await refresh();
    } catch (err) {
      if (err instanceof ApiError && err.code === "conflict") {
        setDeleteError(
          "This connection is still used by one or more agents. Remove or repoint them first.",
        );
      } else {
        setDeleteError(err instanceof Error ? err.message : "failed to delete connection");
      }
    }
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <PageHeader
        title="Connections"
        description="Databases Datapilot can read from, analyze and (optionally) write to."
        actions={
          <Button onClick={() => setShowForm((v) => !v)} variant={showForm ? "secondary" : "primary"}>
            {showForm ? "Cancel" : "Add connection"}
          </Button>
        }
      />

      {error ? (
        <div className="mb-6">
          <ErrorState description={error} onRetry={refresh} />
        </div>
      ) : null}
      {deleteError ? (
        <div className="mb-6">
          <ErrorState description={deleteError} />
        </div>
      ) : null}
      {rowError ? (
        <div className="mb-6">
          <ErrorState
            description={rowError}
            action={
              <Button variant="secondary" size="sm" onClick={() => setRowError(null)}>
                Dismiss
              </Button>
            }
          />
        </div>
      ) : null}

      {editingId ? (
        <Card className="mb-8">
          <h2 className="mb-4 text-lg font-medium text-foreground">Edit connection</h2>
          {editError ? (
            <div className="mb-4">
              <ErrorState description={editError} />
            </div>
          ) : null}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FormField label="Name">
              <Input
                required
                value={editForm.name ?? ""}
                onChange={(e) => setEditForm({ ...editForm, name: e.target.value })}
              />
            </FormField>
            <FormField label="Host">
              <Input
                required
                value={editForm.host ?? ""}
                onChange={(e) => setEditForm({ ...editForm, host: e.target.value })}
              />
            </FormField>
            <FormField label="Port">
              <Input
                required
                inputMode="numeric"
                pattern="[0-9]*"
                value={editForm.port ? String(editForm.port) : ""}
                onChange={(e) => {
                  const digits = e.target.value.replace(/\D/g, "");
                  setEditForm({ ...editForm, port: digits === "" ? 0 : Number(digits) });
                }}
              />
            </FormField>
            <FormField label="Database">
              <Input
                required
                value={editForm.database ?? ""}
                onChange={(e) => setEditForm({ ...editForm, database: e.target.value })}
              />
            </FormField>
            <FormField label="SSL mode">
              <Select
                value={editForm.ssl_mode ?? "disable"}
                onChange={(e) =>
                  setEditForm({
                    ...editForm,
                    ssl_mode: e.target.value as ConnectionUpdateRequest["ssl_mode"],
                  })
                }
              >
                <option value="disable">disable</option>
                <option value="require">require</option>
                <option value="verify-full">verify-full</option>
              </Select>
            </FormField>
            <div />
            <FormField
              label="Read user"
              hint="Leave blank to keep the current username."
            >
              <Input
                value={editForm.read_user ?? ""}
                onChange={(e) => setEditForm({ ...editForm, read_user: e.target.value })}
              />
            </FormField>
            <FormField
              label="Read password"
              hint="Leave blank to keep the current password — only fill this in to renew an expired one."
            >
              <PasswordInput
                value={editForm.read_password ?? ""}
                onChange={(e) => setEditForm({ ...editForm, read_password: e.target.value })}
              />
            </FormField>
            <FormField label="Write user" hint="Leave blank to keep the current username.">
              <Input
                value={editForm.write_user ?? ""}
                onChange={(e) => setEditForm({ ...editForm, write_user: e.target.value })}
              />
            </FormField>
            <FormField label="Write password" hint="Leave blank to keep the current password.">
              <PasswordInput
                value={editForm.write_password ?? ""}
                onChange={(e) => setEditForm({ ...editForm, write_password: e.target.value })}
              />
            </FormField>
          </div>
          <div className="mt-6 flex gap-2">
            <Button loading={editSaving} onClick={handleSaveEdit}>
              Save changes
            </Button>
            <Button variant="secondary" disabled={editSaving} onClick={() => setEditingId(null)}>
              Cancel
            </Button>
          </div>
        </Card>
      ) : null}

      {showForm ? (
        <Card className="mb-8">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FormField label="Project" hint="The project this connection belongs to.">
              <Select
                required
                value={form.project_id}
                onChange={(e) => setForm({ ...form, project_id: e.target.value })}
              >
                {projects === null ? (
                  <option value="">Loading projects…</option>
                ) : projects.length === 0 ? (
                  <option value="">No projects found</option>
                ) : (
                  projects.map((project) => (
                    <option key={project.id} value={project.id}>
                      {project.name}
                    </option>
                  ))
                )}
              </Select>
            </FormField>
            <FormField label="Name">
              <Input
                required
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </FormField>
            <FormField label="Host">
              <Input
                required
                value={form.host}
                onChange={(e) => setForm({ ...form, host: e.target.value })}
              />
            </FormField>
            <FormField label="Port">
              <Input
                required
                inputMode="numeric"
                pattern="[0-9]*"
                value={form.port === 0 ? "" : String(form.port)}
                onChange={(e) => {
                  const digits = e.target.value.replace(/\D/g, "");
                  setForm({ ...form, port: digits === "" ? 0 : Number(digits) });
                }}
              />
            </FormField>
            <FormField label="Database">
              <Input
                required
                value={form.database}
                onChange={(e) => setForm({ ...form, database: e.target.value })}
              />
            </FormField>
            <FormField label="SSL mode" hint={SSL_MODE_HINT[form.ssl_mode]}>
              <Select
                value={form.ssl_mode}
                onChange={(e) =>
                  setForm({
                    ...form,
                    ssl_mode: e.target.value as ConnectionCreateRequest["ssl_mode"],
                  })
                }
              >
                <option value="disable">disable</option>
                <option value="require">require</option>
                <option value="verify-full">verify-full</option>
              </Select>
            </FormField>
            <FormField label="Read user" hint="Used for queries, analysis and agent reads.">
              <Input
                required
                value={form.read_user}
                onChange={(e) => setForm({ ...form, read_user: e.target.value })}
              />
            </FormField>
            <FormField label="Read password">
              <PasswordInput
                required
                value={form.read_password}
                onChange={(e) => setForm({ ...form, read_password: e.target.value })}
              />
            </FormField>
            <FormField label="Write user" hint="Optional — only needed if agents will write to this database.">
              <Input
                value={form.write_user ?? ""}
                onChange={(e) => setForm({ ...form, write_user: e.target.value })}
              />
            </FormField>
            <FormField label="Write password" hint="Optional.">
              <PasswordInput
                value={form.write_password ?? ""}
                onChange={(e) => setForm({ ...form, write_password: e.target.value })}
              />
            </FormField>
          </div>
          <div className="mt-6 flex gap-2">
            <Button variant="secondary" disabled={saving} onClick={() => handleSave(false)}>
              Save
            </Button>
            <Button loading={saving} onClick={() => handleSave(true)}>
              Save and test
            </Button>
          </div>
        </Card>
      ) : null}

      {connections !== null && connections.length === 0 ? (
        <EmptyState
          title="No connections yet"
          description="Add a connection to a Postgres database to start analyzing it or building agents on top of it."
          action={<Button onClick={() => setShowForm(true)}>Add connection</Button>}
        />
      ) : (
        <Table
          columns={[
            {
              key: "name",
              header: "Name",
              render: (c: ConnectionOut) => (
                <Link href={`/connections/${c.id}`} className="font-medium text-primary hover:underline">
                  {c.name}
                </Link>
              ),
            },
            {
              key: "database",
              header: "Database",
              render: (c: ConnectionOut) => `${c.host}:${c.port}/${c.database}`,
            },
            {
              key: "status",
              header: "Status",
              render: (c: ConnectionOut) => (
                <Badge tone={STATUS_TONE[c.status] ?? "neutral"}>{c.status}</Badge>
              ),
            },
            {
              key: "last_tested_at",
              header: "Last tested",
              render: (c: ConnectionOut) => c.last_tested_at ?? "never",
            },
            {
              key: "analysis",
              header: "Analysis",
              render: (c: ConnectionOut) => {
                const status = analysis[c.id]?.last_run_status;
                return status ? (
                  <Badge tone={ANALYSIS_TONE[status] ?? "neutral"}>
                    {ANALYSIS_LABEL[status] ?? status}
                  </Badge>
                ) : (
                  <span className="text-xs text-muted-foreground">Not analyzed</span>
                );
              },
            },
            {
              key: "actions",
              header: "",
              render: (c: ConnectionOut) =>
                confirmDeleteId === c.id ? (
                  <span className="flex items-center justify-end gap-2">
                    <span className="text-xs text-muted-foreground">
                      Delete? Agents using it will block this.
                    </span>
                    <Button variant="danger" size="sm" onClick={() => handleDelete(c.id)}>
                      Confirm
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirmDeleteId(null)}>
                      Cancel
                    </Button>
                  </span>
                ) : (
                  <span className="flex items-center justify-end gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={testingId === c.id}
                      onClick={() => handleTestRow(c.id)}
                    >
                      Test
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      loading={analyzingId === c.id}
                      disabled={
                        analysis[c.id]?.last_run_status === "queued" ||
                        analysis[c.id]?.last_run_status === "running"
                      }
                      onClick={() => handleReanalyzeRow(c.id)}
                    >
                      Re-run analysis
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => startEdit(c)}>
                      Edit
                    </Button>
                    <Button variant="ghost" size="sm" onClick={() => setConfirmDeleteId(c.id)}>
                      Delete
                    </Button>
                  </span>
                ),
            },
          ]}
          rows={connections ?? []}
          rowKey={(c) => c.id}
          isLoading={connections === null}
        />
      )}
    </main>
  );
}
