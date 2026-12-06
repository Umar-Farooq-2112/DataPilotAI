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
import {
  type KnowledgeMapSummaryOut,
  analyzeConnection,
  getKnowledgeMapSummary,
} from "@/lib/api-client/knowledge-map";
import {
  Badge,
  type BadgeTone,
  Button,
  Card,
  CodeBlock,
  ErrorState,
  Input,
  Skeleton,
  Table,
  Textarea,
} from "@/src/components/ui";

type Tab = "test" | "schema" | "query" | "analysis";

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

const CHECK_TONE: Record<"pass" | "warning" | "fail", BadgeTone> = {
  pass: "success",
  warning: "warning",
  fail: "danger",
};

function CheckRow({ check }: { check: CheckResultOut }) {
  const state = check.is_warning ? "warning" : check.ok ? "pass" : "fail";
  return (
    <Card>
      <div className="flex items-center gap-2">
        <Badge tone={CHECK_TONE[state]}>{state.toUpperCase()}</Badge>
        <span className="font-medium text-foreground">{check.name}</span>
      </div>
      <p className="mt-1 text-sm text-muted-foreground">{check.detail}</p>
      {!check.ok && FIX_HINTS[check.name] && (
        <div className="mt-2 text-sm text-muted-foreground">
          <span className="font-medium text-foreground">Fix: </span>
          {FIX_HINTS[check.name]}
          {check.name === "no_table_write_privilege" && (
            <CodeBlock className="mt-2" code={SAFE_ROLE_SQL} language="sql" />
          )}
        </div>
      )}
    </Card>
  );
}

const TAB_LABEL: Record<Tab, string> = {
  test: "Test results",
  schema: "Schema",
  query: "Query",
  analysis: "Analysis summary",
};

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
  const [analysis, setAnalysis] = useState<KnowledgeMapSummaryOut | null>(null);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [reanalyzing, setReanalyzing] = useState(false);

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

  async function loadAnalysis() {
    setAnalysisError(null);
    try {
      setAnalysis(await getKnowledgeMapSummary(id));
    } catch (err) {
      setAnalysisError(
        err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
      );
    }
  }

  async function handleReanalyze() {
    setReanalyzing(true);
    try {
      await analyzeConnection(id);
    } catch (err) {
      // 409: a run is already queued/running for this connection - same outcome as starting one.
      if (!(err instanceof ApiError && err.status === 409)) {
        setAnalysisError(
          err instanceof ApiError ? `${err.code}: ${err.message}` : String(err),
        );
      }
    } finally {
      setReanalyzing(false);
    }
    await loadAnalysis();
  }

  // While a run is in flight, poll so the tab flips to the fresh summary without a manual
  // refresh.
  useEffect(() => {
    if (tab !== "analysis") return;
    const status = analysis?.last_run_status;
    if (status !== "queued" && status !== "running") return;
    const interval = setInterval(() => {
      // eslint-disable-next-line @typescript-eslint/no-floating-promises
      loadAnalysis();
    }, 3_000);
    return () => clearInterval(interval);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab, analysis?.last_run_status]);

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
    return (
      <main className="mx-auto max-w-4xl p-8">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="mt-2 h-4 w-96" />
      </main>
    );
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
      <h1 className="text-2xl font-semibold text-foreground">{connection.name}</h1>
      <p className="mb-6 text-sm text-muted-foreground">
        {connection.host}:{connection.port}/{connection.database} (
        {connection.ssl_mode})
      </p>

      <div role="tablist" className="mb-4 flex gap-4 border-b border-border">
        {(["test", "schema", "query", "analysis"] as Tab[]).map((t) => (
          <button
            key={t}
            type="button"
            role="tab"
            aria-selected={tab === t}
            className={`border-b-2 px-2 py-2 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
              tab === t
                ? "border-primary text-foreground"
                : "border-transparent text-muted-foreground hover:border-border hover:text-foreground"
            }`}
            onClick={() => {
              setTab(t);
              if (t === "schema" && !snapshot) loadSchema();
              if (t === "analysis") loadAnalysis();
            }}
          >
            {TAB_LABEL[t]}
          </button>
        ))}
      </div>

      {tab === "test" && (
        <div>
          <Button className="mb-4" loading={testing} onClick={handleTest}>
            Run test
          </Button>
          {testResult && (
            <div>
              <p className="mb-2 font-medium text-foreground">Overall: {testResult.status}</p>
              <div className="space-y-3">
                {testResult.checks.map((c, i) => (
                  // The backend legitimately runs some checks (e.g. "not_superuser") once per
                  // login, so `c.name` alone isn't a unique key.
                  <CheckRow key={`${c.name}-${i}`} check={c} />
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {tab === "schema" && (
        <div>
          <Input
            className="mb-4"
            placeholder="Search tables…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {snapshotError ? (
            <div className="mb-4">
              <ErrorState description={snapshotError} />
            </div>
          ) : null}
          {filteredTables.map((t) => (
            <div key={`${t.schema_name}.${t.name}`} className="mb-4">
              <div className="font-medium text-foreground">
                {t.schema_name}.{t.name}{" "}
                <span className="text-xs text-muted-foreground">
                  (~{t.estimated_row_count ?? 0} rows)
                </span>
              </div>
              <ul className="ml-4 text-sm text-muted-foreground">
                {t.columns.map((c) => (
                  <li key={c.name}>
                    {c.name} — {c.data_type}
                    {t.primary_key?.columns.includes(c.name) && (
                      <Badge className="ml-1">PK</Badge>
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
          <Textarea
            className="mb-2 font-mono"
            rows={4}
            value={sql}
            onChange={(e) => setSql(e.target.value)}
          />
          <Button className="mb-4" loading={running} onClick={handleRunQuery}>
            Run
          </Button>
          {queryError ? (
            <div className="mb-4">
              <ErrorState title="Rejected" description={queryError} />
            </div>
          ) : null}
          {queryResult && (
            <div>
              {queryResult.truncated && (
                <p className="mb-2 text-xs text-warning">
                  Results truncated at {queryResult.row_count} rows.
                </p>
              )}
              <Table
                columns={queryResult.columns.map((c, colIndex) => ({
                  key: c.name,
                  header: c.name,
                  render: (entry: { row: unknown[] }) => JSON.stringify(entry.row[colIndex]),
                }))}
                rows={queryResult.rows.map((row, i) => ({ row, i }))}
                rowKey={(entry) => String(entry.i)}
              />
            </div>
          )}
        </div>
      )}

      {tab === "analysis" && (
        <div>
          <div className="mb-4 flex items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              loading={reanalyzing}
              disabled={
                analysis?.last_run_status === "queued" ||
                analysis?.last_run_status === "running"
              }
              onClick={handleReanalyze}
            >
              Re-run analysis
            </Button>
            {analysis?.last_run_status === "queued" ||
            analysis?.last_run_status === "running" ? (
              <span className="text-sm text-muted-foreground">
                Analysis is running - this will refresh automatically.
              </span>
            ) : null}
          </div>
          {analysisError ? (
            <ErrorState description={analysisError} onRetry={loadAnalysis} />
          ) : null}
          {analysis?.summary_markdown ? (
            <CodeBlock code={analysis.summary_markdown} language="markdown" />
          ) : analysis ? (
            <p className="text-sm text-muted-foreground">
              {analysis.last_run_status && analysis.last_run_status !== "succeeded"
                ? `Analysis ${analysis.last_run_status}.`
                : "No analysis summary yet."}
            </p>
          ) : null}
        </div>
      )}
    </main>
  );
}
