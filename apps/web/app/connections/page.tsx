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

function StatusBadge({ status }: { status: string }) {
  const color =
    status === "ready"
      ? "bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-200"
      : status === "failed"
        ? "bg-red-100 text-red-800 dark:bg-red-900 dark:text-red-200"
        : "bg-zinc-200 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300";
  return (
    <span className={`rounded px-2 py-0.5 text-xs font-medium ${color}`}>
      {status}
    </span>
  );
}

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
      setConnections(await listConnections());
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "failed to load connections",
      );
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
          setError(
            err instanceof Error ? err.message : "failed to load connections",
          );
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
      setError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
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
        setDeleteError(
          err instanceof Error ? err.message : "failed to delete connection",
        );
      }
    }
  }

  return (
    <main className="mx-auto max-w-4xl p-8">
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold">Connections</h1>
        <button
          className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
          onClick={() => setShowForm((v) => !v)}
        >
          {showForm ? "Cancel" : "Add connection"}
        </button>
      </div>

      {error && <p className="mb-4 text-sm text-red-600">{error}</p>}
      {deleteError && (
        <p className="mb-4 text-sm text-red-600">{deleteError}</p>
      )}

      {showForm && (
        <div className="mb-8 rounded border border-zinc-300 p-4 dark:border-zinc-700">
          <div className="grid grid-cols-2 gap-3">
            <input
              className="input"
              placeholder="Project id"
              value={form.project_id}
              onChange={(e) => setForm({ ...form, project_id: e.target.value })}
            />
            <input
              className="input"
              placeholder="Name"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
            />
            <input
              className="input"
              placeholder="Host"
              value={form.host}
              onChange={(e) => setForm({ ...form, host: e.target.value })}
            />
            <input
              className="input"
              type="number"
              placeholder="Port"
              value={form.port}
              onChange={(e) =>
                setForm({ ...form, port: Number(e.target.value) })
              }
            />
            <input
              className="input"
              placeholder="Database"
              value={form.database}
              onChange={(e) => setForm({ ...form, database: e.target.value })}
            />
            <select
              className="input"
              value={form.ssl_mode}
              onChange={(e) =>
                setForm({
                  ...form,
                  ssl_mode: e.target
                    .value as ConnectionCreateRequest["ssl_mode"],
                })
              }
            >
              <option value="disable">disable</option>
              <option value="require">require</option>
              <option value="verify-full">verify-full</option>
            </select>
            <input
              className="input"
              placeholder="Read user"
              value={form.read_user}
              onChange={(e) => setForm({ ...form, read_user: e.target.value })}
            />
            <input
              className="input"
              type="password"
              placeholder="Read password"
              value={form.read_password}
              onChange={(e) =>
                setForm({ ...form, read_password: e.target.value })
              }
            />
            <input
              className="input"
              placeholder="Write user (optional)"
              value={form.write_user ?? ""}
              onChange={(e) => setForm({ ...form, write_user: e.target.value })}
            />
            <input
              className="input"
              type="password"
              placeholder="Write password"
              value={form.write_password ?? ""}
              onChange={(e) =>
                setForm({ ...form, write_password: e.target.value })
              }
            />
          </div>
          <div className="mt-4 flex gap-2">
            <button
              disabled={saving}
              className="rounded border border-zinc-400 px-4 py-2 text-sm"
              onClick={() => handleSave(false)}
            >
              Save
            </button>
            <button
              disabled={saving}
              className="rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
              onClick={() => handleSave(true)}
            >
              Save and test
            </button>
          </div>
        </div>
      )}

      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="border-b border-zinc-300 text-left dark:border-zinc-700">
            <th className="py-2">Name</th>
            <th className="py-2">Database</th>
            <th className="py-2">Status</th>
            <th className="py-2">Last tested</th>
            <th className="py-2" />
          </tr>
        </thead>
        <tbody>
          {(connections ?? []).map((c) => (
            <tr
              key={c.id}
              className="border-b border-zinc-200 dark:border-zinc-800"
            >
              <td className="py-2">
                <Link href={`/connections/${c.id}`} className="underline">
                  {c.name}
                </Link>
              </td>
              <td className="py-2">
                {c.host}:{c.port}/{c.database}
              </td>
              <td className="py-2">
                <StatusBadge status={c.status} />
              </td>
              <td className="py-2">{c.last_tested_at ?? "never"}</td>
              <td className="py-2 text-right">
                {confirmDeleteId === c.id ? (
                  <span className="flex items-center justify-end gap-2">
                    <span className="text-xs">
                      Delete? Agents using it will block this.
                    </span>
                    <button
                      className="text-xs text-red-600"
                      onClick={() => handleDelete(c.id)}
                    >
                      Confirm
                    </button>
                    <button
                      className="text-xs"
                      onClick={() => setConfirmDeleteId(null)}
                    >
                      Cancel
                    </button>
                  </span>
                ) : (
                  <button
                    className="text-xs underline"
                    onClick={() => setConfirmDeleteId(c.id)}
                  >
                    Delete
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {connections !== null && connections.length === 0 && (
        <p className="mt-4 text-sm text-zinc-500">No connections yet.</p>
      )}
    </main>
  );
}
