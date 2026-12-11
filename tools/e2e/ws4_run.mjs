// WS4 evaluation driver (Playwright APIRequestContext - no visible browser). One reusable script for
// every stage of the tool/server generation study. Secrets never printed or written to the repo.
//
//   node tools/e2e/ws4_run.mjs login                          # signs in with ADMIN_EMAIL/ADMIN_PASSWORD from .env
//   node tools/e2e/ws4_run.mjs endpoints [--dbs a,b]          # stage 1: one endpoint per db (all tables, no tools)
//   node tools/e2e/ws4_run.mjs clean                          # remove every tool from the known endpoints
//   node tools/e2e/ws4_run.mjs tools [--dbs a,b] [--limit N] [--only id,id]   # stage 2: one tool prompt at a time
//   node tools/e2e/ws4_run.mjs servers [--dbs a,b] [--variant good|terse] [--limit N] [--only id,id]
//                                                             # stage 3: one endpoint per server prompt
//
// State (endpoint ids/URLs/tokens, saved session): .eval-backups/ws4_state.json + ws4_auth.json (git-excluded).
// Results (no secrets): docs/research/results/ws4-tool-synthesis/<run-id>/<stage>-<db>.json
// Every call that is not a clean success is also appended to <run-dir>/errors.jsonl (the bug tracker feed).
import { createRequire } from "node:module";
import fs from "node:fs";
import path from "node:path";

const require = createRequire(path.resolve("apps/web/package.json"));
const { request: pwRequest } = require("@playwright/test");

const API = process.env.API_URL ?? "http://localhost:8000";
const AUTH = path.resolve(".eval-backups/ws4_auth.json");
const STATE = path.resolve(".eval-backups/ws4_state.json");
const ALL_DBS = ["airlines", "chinook", "adventureworks", "pagila", "lahman", "tpch"];
const SERVER_DBS = ["airlines", "chinook", "adventureworks"];
const [stage, ...rest] = process.argv.slice(2);
const opt = (n, d) => (rest.includes(n) ? rest[rest.indexOf(n) + 1] : d);

const readState = () => (fs.existsSync(STATE) ? JSON.parse(fs.readFileSync(STATE, "utf8")) : { endpoints: {}, servers: {} });
const writeState = (s) => { fs.mkdirSync(path.dirname(STATE), { recursive: true }); fs.writeFileSync(STATE, JSON.stringify(s, null, 2)); };

function envValue(key) {
  const line = fs.readFileSync(".env", "utf8").split(/\r?\n/).find((l) => l.startsWith(`${key}=`));
  return line ? line.slice(key.length + 1).trim().replace(/^["']|["']$/g, "") : "";
}

async function login() {
  const ctx = await pwRequest.newContext({ baseURL: API });
  const r = await ctx.post("/v1/auth/login", { data: { email: envValue("ADMIN_EMAIL"), password: envValue("ADMIN_PASSWORD") } });
  if (r.status() !== 200) throw new Error(`login failed: ${r.status()}`);
  const body = await r.json();
  fs.mkdirSync(path.dirname(AUTH), { recursive: true });
  fs.writeFileSync(AUTH, JSON.stringify({ storage: await ctx.storageState(), csrf: body.csrf_token }));
  console.log("login ok");
}

async function client() {
  if (!fs.existsSync(AUTH)) await login();
  let a = JSON.parse(fs.readFileSync(AUTH, "utf8"));
  const ctx = await pwRequest.newContext({ baseURL: API, storageState: a.storage });
  let me = await ctx.get("/v1/auth/me");
  if (me.status() !== 200) { await login(); a = JSON.parse(fs.readFileSync(AUTH, "utf8")); return client(); }
  const csrf = (await me.json()).csrf_token ?? a.csrf;
  const runId = opt("--run-id", new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19));
  const dir = path.resolve(`docs/research/results/ws4-tool-synthesis/${runId}`);
  fs.mkdirSync(dir, { recursive: true });
  const call = async (method, url, body, ctxLabel = "") => {
    const t0 = Date.now();
    let r;
    for (let attempt = 1; ; attempt++) {
      try {
        r = await ctx.fetch(url, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, timeout: 900000, data: body === undefined ? undefined : JSON.stringify(body) });
        break;
      } catch (e) {
        if (attempt >= 4) throw e;
        await new Promise((res) => setTimeout(res, 3000 * attempt));
      }
    }
    let json = null; try { json = await r.json(); } catch { /* not json */ }
    const out = { status: r.status(), json, seconds: Math.round((Date.now() - t0) / 1000) };
    if (out.status >= 400) fs.appendFileSync(path.join(dir, "errors.jsonl"), JSON.stringify({ at: new Date().toISOString(), method, url, ctx: ctxLabel, status: out.status, body: out.json }) + "\n");
    return out;
  };
  return { call, dir, runId };
}

const scopeTables = async (call, connId) => {
  const snap = (await call("GET", `/v1/connections/${connId}/schema-snapshots/latest`)).json;
  return snap.snapshot.tables.filter((t) => t.kind === "table" || t.kind === "partitioned_table").map((t) => `${t.schema_name}.${t.name}`);
};
const toolIn = (x) => ({ name: x.name, description: x.description, kind: x.kind, sql: x.sql ?? "", steps: x.steps ?? [], params_schema: x.params_schema ?? {}, columns: x.columns ?? [], write_policy: x.write_policy ?? "always" });
const fixture = (db) => JSON.parse(fs.readFileSync(`tests/evals/fixtures/ws4_tasks/${db}.json`, "utf8"));
const dbsArg = (def) => opt("--dbs", def.join(",")).split(",");
const only = () => (opt("--only", "") ? opt("--only").split(",") : null);

async function createEndpoint(call, conn, tables, name) {
  const c = await call("POST", "/v1/mcp-endpoints", { connection_id: conn.id, name: name.slice(0, 100), tables, tools: [], acknowledge_write_tools: true, acknowledge_delete_tools: true }, name);
  if (c.status !== 201) return null;
  // Endpoint creation auto-generates get/list/search tools for every table; the study starts from zero tools.
  const names = (c.json.tools ?? []).map((t) => t.name);
  if (names.length) await call("PATCH", `/v1/mcp-endpoints/${c.json.id}`, { remove_tools: names }, `${name}/clean`);
  return c.json;
}

async function draftApply(call, conn, tables, endpoint, prompt, label) {
  const d = await call("POST", "/v1/mcp-endpoints/draft-tools", { connection_id: conn.id, tables, prompt, existing_endpoint_id: endpoint.id }, label);
  const rec = { draft_status: d.status, seconds: d.seconds };
  if (d.status !== 200) { rec.error = d.json; return rec; }
  rec.message = d.json.message ?? null; rec.failed = d.json.failed ?? []; rec.tools = d.json.tools ?? [];
  if (rec.tools.length) {
    const p = await call("PATCH", `/v1/mcp-endpoints/${endpoint.id}`, { tools: rec.tools.map(toolIn), acknowledge_delete_tools: true }, label);
    rec.apply_status = p.status; if (p.status !== 200) rec.apply_error = p.json;
  }
  return rec;
}

async function main() {
  if (stage === "login") return login();
  const { call, dir } = await client();
  const state = readState();
  const connections = (await call("GET", "/v1/connections")).json;

  if (stage === "endpoints") {
    for (const db of dbsArg(ALL_DBS)) {
      const conn = connections.find((c) => c.name === db); if (!conn) { console.log(`skip ${db}`); continue; }
      if (state.endpoints[db]) { console.log(`${db}: exists ${state.endpoints[db].endpoint_id}`); continue; }
      const tables = await scopeTables(call, conn.id);
      const e = await createEndpoint(call, conn, tables, `ws4-${db}-tools`);
      if (!e) { console.log(`${db}: create failed (see errors.jsonl)`); continue; }
      state.endpoints[db] = { endpoint_id: e.id, mcp_url: e.url ?? e.mcp_url ?? null, token: e.token, connection_id: conn.id, tables: tables.length };
      writeState(state); console.log(`${db}: endpoint ${e.id} (${tables.length} tables)`);
    }
    return;
  }

  if (stage === "clean") {   // strip every tool from the known endpoints (re-runnable)
    const ids = [...Object.values(state.endpoints), ...Object.values(state.servers)].map((e) => e.endpoint_id);
    for (const id of ids) {
      const e = (await call("GET", `/v1/mcp-endpoints/${id}`)).json;
      const names = (e.tools ?? []).map((t) => t.name);
      if (names.length) await call("PATCH", `/v1/mcp-endpoints/${id}`, { remove_tools: names }, "clean");
      console.log(`${id}: removed ${names.length}`);
    }
    return;
  }

  if (stage === "tools") {
    const limit = Number(opt("--limit", "0")); const ids = only();
    for (const db of dbsArg(ALL_DBS)) {
      const conn = connections.find((c) => c.name === db); const ep = state.endpoints[db];
      if (!conn || !ep) { console.log(`skip ${db}: run 'endpoints' first`); continue; }
      const tables = await scopeTables(call, conn.id);
      let tasks = fixture(db).tasks.filter((t) => t.tool_prompt && (!ids || ids.includes(t.id)));
      if (limit) tasks = tasks.slice(0, limit);
      const tally = { tool: 0, no_tool: 0, error: 0, apply_failed: 0 }; const results = [];
      for (const t of tasks) {
        const rec = { task_id: t.id, shape: t.shape, prompt: t.tool_prompt, ...(await draftApply(call, conn, tables, { id: ep.endpoint_id }, t.tool_prompt, `${db}/${t.id}`)) };
        if (rec.draft_status !== 200) tally.error++; else if (!rec.tools.length) tally.no_tool++; else tally.tool++;
        if (rec.apply_status && rec.apply_status !== 200) tally.apply_failed++;
        results.push(rec); process.stdout.write(rec.tools?.length ? "." : "x");
      }
      fs.writeFileSync(path.join(dir, `tools-${db}.json`), JSON.stringify({ database: db, endpoint_id: ep.endpoint_id, tally, results }, null, 2));
      console.log(`\n${db}: ${JSON.stringify(tally)}`);
    }
    return;
  }

  if (stage === "servers") {
    const variant = opt("--variant", "good"); const limit = Number(opt("--limit", "0")); const ids = only();
    for (const db of dbsArg(SERVER_DBS)) {
      const conn = connections.find((c) => c.name === db); if (!conn) continue;
      const tables = await scopeTables(call, conn.id);
      const file = JSON.parse(fs.readFileSync(`tests/evals/fixtures/ws4_tasks/mcp_servers/${db}.json`, "utf8"));
      let prompts = file.prompts.filter((p) => !ids || ids.includes(p.prompt_id)); if (limit) prompts = prompts.slice(0, limit);
      const tally = { server: 0, empty: 0, error: 0, apply_failed: 0 }; const results = [];
      for (const p of prompts) {
        const key = `${p.prompt_id}:${variant}`;
        let ep = state.servers[key];
        if (!ep) {
          const e = await createEndpoint(call, conn, tables, `ws4-srv-${p.prompt_id}-${variant}`);
          if (!e) { tally.error++; results.push({ prompt_id: p.prompt_id, error: "endpoint create failed" }); continue; }
          ep = state.servers[key] = { endpoint_id: e.id, mcp_url: e.url ?? e.mcp_url ?? null, token: e.token, connection_id: conn.id, db };
          writeState(state);
        }
        const prompt = variant === "terse" ? p.terse_prompt : p.user_prompt;
        const rec = { prompt_id: p.prompt_id, category: p.category, variant, endpoint_id: ep.endpoint_id, prompt, expected_tool_count: p.evaluation?.expected_tool_count, ...(await draftApply(call, conn, tables, { id: ep.endpoint_id }, prompt, `${db}/${key}`)) };
        if (rec.draft_status !== 200) tally.error++; else if (!rec.tools.length) tally.empty++; else tally.server++;
        if (rec.apply_status && rec.apply_status !== 200) tally.apply_failed++;
        results.push(rec); process.stdout.write(rec.tools?.length ? "." : "x");
      }
      fs.writeFileSync(path.join(dir, `servers-${variant}-${db}.json`), JSON.stringify({ database: db, variant, tally, results }, null, 2));
      console.log(`\n${db} ${variant}: ${JSON.stringify(tally)}`);
    }
    return;
  }
  console.log("usage: login | endpoints | tools | servers  (see header comment)");
}

main().catch((e) => { console.error(e); process.exit(1); });
