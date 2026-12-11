// Tiny reusable helper. In Git Bash prefix with MSYS_NO_PATHCONV=1 (it rewrites a leading /v1 into a Windows path):
//   MSYS_NO_PATHCONV=1 node tools/e2e/ws4_api.mjs GET /v1/mcp-endpoints/<id>   (prints JSON; uses the saved WS4 session)
import { createRequire } from "node:module"; import fs from "node:fs"; import path from "node:path";
const { request } = createRequire(path.resolve("apps/web/package.json"))("@playwright/test");
const a = JSON.parse(fs.readFileSync(".eval-backups/ws4_auth.json", "utf8"));
const ctx = await request.newContext({ baseURL: process.env.API_URL ?? "http://localhost:8000", storageState: a.storage });
const me = await (await ctx.get("/v1/auth/me")).json();
const [method, url, body] = process.argv.slice(2);
const r = await ctx.fetch(url, { method, headers: { "X-CSRF-Token": me.csrf_token, "Content-Type": "application/json" }, data: body });
console.log(JSON.stringify(await r.json(), null, 1));
