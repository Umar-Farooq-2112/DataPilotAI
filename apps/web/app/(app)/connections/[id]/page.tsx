"use client";

import { use, useEffect, useState } from "react";
import {
  ApiError,
  CheckResultOut,
  ConnectionOut,
  ConnectionTestResponse,
  QueryResponse,
  SchemaSnapshotOut,
  createSchemaSnapshot,
  getConnection,
  getLatestSchemaSnapshot,
  runQuery,
  testConnection,
} from "@/lib/api-client/connections";

type Tab = "test" | "schema" | "query";

/** Plain-language fix hints for the common failing checks (R11). */
const FIX_HINTS: Record<string, string> = {
  not_superuser: "Use a dedicated, non-superuser login for this connection.",
  no_table_write_privilege:
    "The read login can write: use a login that only has SELECT. See the Postgres snippet below.",
  no_createrole: "Revoke CREATEROLE from this role.",
  no_createdb: "Revoke CREATEDB from this role.",
  no_dangerous_role_membership:
    "Revoke membership in the listed built-in roles.",
  no_sequence_update_privilege: "Revoke UPDATE on sequences from this role.",
  no_schema_create_privilege:
    "Revoke CREATE on the listed schema(s) from this role.",
  no_database_create_privilege: "Revoke CREATE on the database from this role.",
};

const SAFE_ROLE_SQL = `CREATE ROLE dp_reader LOGIN PASSWORD 'choose-a-strong-password';
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO dp_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO dp_reader;`;

function CheckRow({ check }: { check: CheckResultOut }) {
  const state = check.is_warning ? "warning" : check.ok ? "pass" : "fail";
  const color =
    state === "pass"
      ? "text-green-700 dark:text-green-400"
      : state === "warning"
        ? "text-amber-700 dark:text-amber-400"
        : "text-red-700 dark:text-red-400";
  return (
    <li className="border-b border-zinc-200 py-2 dark:border-zinc-800">
      <div className={`font-medium ${color}`}>
        {state.toUpperCase()} — {check.name}
      </div>
      <div className="text-sm text-zinc-600 dark:text-zinc-400">
        {check.detail}
      </div>
      {!check.ok && FIX_HINTS[check.name] && (
        <div className="mt-1 text-sm text-zinc-500">
          Fix: {FIX_HINTS[check.name]}
          {check.name === "no_table_write_privilege" && (
            <pre className="mt-2 overflow-x-auto rounded bg-zinc-100 p-2 text-xs dark:bg-zinc-800">
              {SAFE_ROLE_SQL}
            </pre>
          )}
        </div>
      )}
    </li>
  );
}

export default function ConnectionDetailPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = use(params);
  const [connection, setConnection] = useState<ConnectionOut | null>(null);
  const [tab, setTab] = useState<Tab>("test");
  const [testResult, setTestResult] = useState<ConnectionTestResponse | null>(
    null,
  );
  const [testing, setTesting] = useState(false);
  const [snapshot, setSnapshot] = useState<SchemaSnapshotOut | null>(null);
  const [snapshotError, setSnapshotError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sql, setSql] = useState("SELECT 1");
  const [queryResult, setQueryResult] = useState<QueryResponse | null>(null);
  const [queryError, setQueryError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    getConnection(id)
      .then(setConnection)
      .catch(() => setConnection(null));
  }, [id]);

  async function handleTest() {
    setTesting(true);
    try {
      setTestResult(await testConnection(id));
    } catch (err) {
      setTestResult({
        status: "failed",
        checks: [
          {
            name: "request_failed",
            ok: false,
            is_warning: false,
            detail:
              err instanceof ApiError
                ? `${err.code}: ${err.message}`
                : String(err),
          },
        ],
      });
    } finally {
      setTesting(false);
    }
  }

  async function loadSchema() {
    setSnapshotError(null);
    try {
      setSnapshot(await getLatestSchemaSnapshot(id));
    } catch {
      try {
        setSnapshot(await createSchemaSnapshot(id));
      } catch (err) {
        setSnapshotError(
          err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
        );
      }
    }
  }

  async function handleRunQuery() {
    setRunning(true);
    setQueryError(null);
    setQueryResult(null);
    try {
      setQueryResult(await runQuery(id, { sql, params: {}, max_rows: 100 }));
    } catch (err) {
      setQueryError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    } finally {
      setRunning(false);
    }
  }

  if (!connection) {
    return <main className="p-8">Loading…</main>;
  }

  const tables =
    (snapshot?.snapshot?.tables as Array<{
      schema_name: string;
      name: string;
      columns: Array<{
        name: string;
        data_type: string;
        comment: string | null;
      }>;
      primary_key: { columns: string[] } | null;
      estimated_row_count: number | null;
    }>) ?? [];
  const filteredTables = tables.filter(
    (t) => !search || t.name.toLowerCase().includes(search.toLowerCase()),
  );

  return (
    <main className="mx-auto max-w-4xl p-8">
      <h1 className="text-2xl font-semibold">{connection.name}</h1>
      <p className="mb-6 text-sm text-zinc-500">
        {connection.host}:{connection.port}/{connection.database} (
        {connection.ssl_mode})
      </p>

      <div className="mb-4 flex gap-4 border-b border-zinc-300 dark:border-zinc-700">
        {(["test", "schema", "query"] as Tab[]).map((t) => (
          <button
            key={t}
            className={`border-b-2 px-2 py-2 text-sm capitalize ${
              tab === t
                ? "border-black font-medium dark:border-white"
                : "border-transparent"
            }`}
            onClick={() => {
              setTab(t);
              if (t === "schema" && !snapshot) loadSchema();
            }}
          >
            {t === "test" ? "Test results" : t}
          </button>
        ))}
      </div>

      {tab === "test" && (
        <div>
          <button
            disabled={testing}
            className="mb-4 rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
            onClick={handleTest}
          >
            {testing ? "Testing…" : "Run test"}
          </button>
          {testResult && (
            <div>
              <p className="mb-2 font-medium">Overall: {testResult.status}</p>
              <ul>
                {testResult.checks.map((c) => (
                  <CheckRow key={c.name} check={c} />
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {tab === "schema" && (
        <div>
          <input
            className="input mb-4 w-full"
            placeholder="Search tables…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {snapshotError && (
            <p className="text-sm text-red-600">{snapshotError}</p>
          )}
          {filteredTables.map((t) => (
            <div key={`${t.schema_name}.${t.name}`} className="mb-4">
              <div className="font-medium">
                {t.schema_name}.{t.name}{" "}
                <span className="text-xs text-zinc-500">
                  (~{t.estimated_row_count ?? 0} rows)
                </span>
              </div>
              <ul className="ml-4 text-sm">
                {t.columns.map((c) => (
                  <li key={c.name}>
                    {c.name} — {c.data_type}
                    {t.primary_key?.columns.includes(c.name) && (
                      <span className="ml-1 rounded bg-zinc-200 px-1 text-xs dark:bg-zinc-800">
                        PK
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}

      {tab === "query" && (
        <div>
          <textarea
            className="input mb-2 w-full font-mono"
            rows={4}
            value={sql}
            onChange={(e) => setSql(e.target.value)}
          />
          <button
            disabled={running}
            className="mb-4 rounded bg-black px-4 py-2 text-sm font-medium text-white dark:bg-zinc-100 dark:text-black"
            onClick={handleRunQuery}
          >
            {running ? "Running…" : "Run"}
          </button>
          {queryError && (
            <p className="mb-4 text-sm text-red-600">Rejected: {queryError}</p>
          )}
          {queryResult && (
            <div>
              {queryResult.truncated && (
                <p className="mb-2 text-xs text-amber-600">
                  Results truncated at {queryResult.row_count} rows.
                </p>
              )}
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr>
                    {queryResult.columns.map((c) => (
                      <th
                        key={c.name}
                        className="border-b border-zinc-300 text-left dark:border-zinc-700"
                      >
                        {c.name}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {queryResult.rows.map((row, i) => (
                    <tr key={i}>
                      {row.map((value, j) => (
                        <td
                          key={j}
                          className="border-b border-zinc-200 dark:border-zinc-800"
                        >
                          {JSON.stringify(value)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </main>
  );
}
