"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ApiError,
  ConnectionCreateRequest,
  ConnectionOut,
  createConnection,
  deleteConnection,
  listConnections,
  testConnection,
} from "@/lib/api-client/connections";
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

const SSL_MODE_HINT: Record<ConnectionCreateRequest["ssl_mode"], string> = {
  disable: "No TLS. Fine for a local/private database, never for one reachable over the internet.",
  require: "TLS required, but the server's certificate isn't verified.",
  "verify-full": "TLS required and the server's certificate is verified against a trusted CA.",
};

export default function ConnectionsPage() {
  const [connections, setConnections] = useState<ConnectionOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState<ConnectionCreateRequest>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  async function refresh() {
    try {
      setError(null);
      setConnections(await listConnections());
    } catch (err) {
      setError(err instanceof Error ? err.message : "failed to load connections");
    }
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
      setForm(EMPTY_FORM);
      await refresh();
    } catch (err) {
      setError(err instanceof ApiError ? `${err.code}: ${err.message}` : String(err));
    } finally {
      setSaving(false);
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

      {showForm ? (
        <Card className="mb-8">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FormField label="Project ID" hint="The project this connection belongs to.">
              <Input
                required
                value={form.project_id}
                onChange={(e) => setForm({ ...form, project_id: e.target.value })}
              />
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
            <Button disabled={saving} onClick={() => handleSave(true)}>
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
                  <Button variant="ghost" size="sm" onClick={() => setConfirmDeleteId(c.id)}>
                    Delete
                  </Button>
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
