"""SPEC-022 AC15: live end-to-end check of multi-statement / DELETE MCP write tools.

Usage: uv run python -m tools.e2e.spec022_live_check [--keep]
Reads ADMIN_EMAIL/ADMIN_PASSWORD from the environment or .env; never prints them.
Setup DDL and verification queries run as the sample-db admin via `docker compose exec psql`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
API = os.environ.get("E2E_API_URL", "http://localhost:8000")
MCP = os.environ.get("E2E_MCP_URL", "http://localhost:8001")
COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "deploy/docker-compose.yml"]
RESULTS: list[tuple[str, bool, str]] = []


def _env(name: str) -> str:
    if name in os.environ:
        return os.environ[name]
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"{name} not set")


def psql(sql: str, *, stdin: str | None = None) -> str:
    cmd = [*COMPOSE, "exec", "-T", "sample-db", "psql", "-U", "postgres", "-d", "pagila", "-tAq"]
    cmd += ["-v", "ON_ERROR_STOP=1"] + ([] if stdin else ["-c", sql])
    out = subprocess.run(cmd, cwd=ROOT, input=stdin, capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(out.stderr.strip()[:500])
    return out.stdout.strip()


def count(table: str, where: str = "true") -> int:
    return int(psql(f"SELECT count(*) FROM public.{table} WHERE {where}"))


def case(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def setup_db() -> None:
    roles = (ROOT / "tools/seed/roles.sql").read_text()
    # roles already exist, so the CREATE ROLE branch never runs; placeholders are inert here
    roles = roles.replace("{{reader_password}}", "unused").replace("{{writer_password}}", "unused")
    psql("", stdin=roles)
    psql(
        "",
        stdin="""
DROP TABLE IF EXISTS public.e2e_line, public.e2e_child, public.e2e_parent;
CREATE TABLE public.e2e_parent(id serial primary key, name text not null);
CREATE TABLE public.e2e_child(id serial primary key,
  parent_id int not null references public.e2e_parent on delete cascade, qty int not null);
CREATE TABLE public.e2e_line(id serial primary key,
  parent_id int not null references public.e2e_parent, qty int not null);
GRANT SELECT, INSERT, UPDATE, DELETE
  ON public.e2e_parent, public.e2e_child, public.e2e_line TO dp_writer;
GRANT SELECT
  ON public.e2e_parent, public.e2e_child, public.e2e_line TO dp_reader;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO dp_writer;
""",
    )


def tools_payload() -> list[dict[str, Any]]:
    name_qty = {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 60},
            "qty": {"type": "integer", "minimum": 1, "maximum": 100},
        },
        "required": ["name", "qty"],
    }
    name_only = {
        "type": "object",
        "properties": {"name": {"type": "string", "maxLength": 60}},
        "required": ["name"],
    }
    ins_parent = "INSERT INTO public.e2e_parent (name) VALUES (:name)"
    ref = {"parent_id": {"step": 1, "column": "id"}}
    good = [
        {"sql": ins_parent},
        {"sql": "INSERT INTO public.e2e_child (parent_id, qty) VALUES (:parent_id, :qty)",
         "refs": ref},
    ]
    bad = [
        {"sql": ins_parent},
        {"sql": "INSERT INTO public.e2e_child (parent_id, qty) VALUES (:parent_id, NULL)",
         "refs": ref},
    ]
    restrict = [
        {"sql": ins_parent},
        {"sql": "INSERT INTO public.e2e_line (parent_id, qty) VALUES (:parent_id, :qty)",
         "refs": ref},
    ]
    return [
        {"name": "create_parent_with_line", "description": "Parent and RESTRICT-FK line",
         "kind": "write", "write_policy": "auto", "params_schema": name_qty, "steps": restrict},
        {"name": "create_parent_with_child", "description": "Create parent and child",
         "kind": "write", "write_policy": "auto", "params_schema": name_qty, "steps": good},
        {"name": "create_parent_with_child_approved",
         "description": "Create parent and child (approval)", "kind": "write",
         "write_policy": "always", "params_schema": name_qty, "steps": good},
        {"name": "create_then_bad_child", "description": "Parent then failing child",
         "kind": "write", "write_policy": "auto", "params_schema": name_only, "steps": bad},
        {"name": "delete_parent", "description": "Delete one parent", "kind": "write",
         "write_policy": "auto",
         "params_schema": {"type": "object",
                           "properties": {"id": {"type": "integer", "minimum": 1}},
                           "required": ["id"]},
         "sql": "DELETE FROM public.e2e_parent WHERE id = :id"},
    ]


class Mcp:
    def __init__(self, url: str, token: str) -> None:
        self.url, self.token, self.n = url, token, 0

    def call(self, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        self.n += 1
        r = httpx.post(
            self.url,
            timeout=90,
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.token}",
            },
            json={"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                  "params": {"name": tool, "arguments": args}},
        )
        r.raise_for_status()
        body = r.text
        if "data:" in body:
            body = next(ln[5:].strip() for ln in body.splitlines() if ln.startswith("data:"))
        res: dict[str, Any] = json.loads(body)["result"]
        res.setdefault("structuredContent", {})
        return res


def main() -> int:
    keep = "--keep" in sys.argv
    setup_db()
    api = httpx.Client(base_url=API, timeout=60)
    r = api.post(
        "/v1/auth/login", json={"email": _env("ADMIN_EMAIL"), "password": _env("ADMIN_PASSWORD")}
    )
    r.raise_for_status()
    api.headers["X-CSRF-Token"] = r.json()["csrf_token"]
    conns = api.get("/v1/connections").json()
    conns = conns if isinstance(conns, list) else conns.get("items", conns)
    cid = next(c["id"] for c in conns if c["name"] == "pagila")
    api.post(f"/v1/connections/{cid}/schema-snapshots").raise_for_status()

    tag = uuid.uuid4().hex[:8]
    r = api.post(
        "/v1/mcp-endpoints",
        headers={"Idempotency-Key": f"e2e-{tag}"},
        json={"connection_id": cid, "name": f"e2e-spec022-{tag}",
              "tables": ["public.e2e_parent", "public.e2e_child", "public.e2e_line"],
              "tools": tools_payload(),
              "acknowledge_write_tools": True, "acknowledge_delete_tools": True},
    )
    if r.status_code != 201:
        print("endpoint create failed", r.status_code, r.text[:1500])
        return 1
    ep = r.json()
    mcp = Mcp(f"{MCP}/mcp/{ep['id']}/", ep["token"])
    try:
        run_cases(api, mcp, ep)
    finally:
        if not keep:
            api.delete(f"/v1/mcp-endpoints/{ep['id']}")
            psql("DROP TABLE IF EXISTS public.e2e_line, public.e2e_child, public.e2e_parent;")
    bad = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} passed")
    return 1 if bad else 0


def run_ids(api: httpx.Client, run_id: str) -> dict[str, str]:
    steps = api.get(f"/v1/runs/{run_id}").json()["steps"]
    return {s["node_id"]: s["id"] for s in steps if s["node_type"] == "mcp_write"}


def undo(api: httpx.Client, step_id: str) -> httpx.Response:
    return api.post(f"/v1/steps/{step_id}/undo", json={"confirm": True})


def pid(name: str) -> int:
    return int(psql(f"SELECT id FROM public.e2e_parent WHERE name='{name}'"))


def _approval_id(res: dict[str, Any]) -> str | None:
    aid = res["structuredContent"].get("approval_id")
    return str(aid) if aid else None


def run_cases(api: httpx.Client, mcp: Mcp, ep: dict[str, Any]) -> None:
    tools = {t["name"]: t for t in ep["tools"]}
    eff = tools["delete_parent"]["effects"]
    case("effects: cascade + partial",
         eff["cascades_to"] == ["public.e2e_child"] and eff["undo"] == "partial", str(eff))

    # AC3 + AC10
    n = f"ac3-{uuid.uuid4().hex[:6]}"
    res = mcp.call("create_parent_with_child", {"name": n, "qty": 3})
    sc = res["structuredContent"]
    ok = (not res.get("isError") and count("e2e_parent", f"name='{n}'") == 1
          and sc.get("affected_rows") == 2
          and count("e2e_child", f"parent_id={pid(n)} AND qty=3") == 1)
    case("AC3/AC10 multi-statement insert with ref", ok, json.dumps(sc)[:300])
    ac3_run, ac3_name = sc.get("run_id"), n

    # AC4
    n = f"ac4-{uuid.uuid4().hex[:6]}"
    res = mcp.call("create_then_bad_child", {"name": n})
    txt = json.dumps(res)
    ok = (count("e2e_parent", f"name='{n}'") == 1
          and count("e2e_child", f"parent_id={pid(n)}") == 0
          and "statement 2" in txt and "statements 1-1 were applied" in txt)
    ok = ok and bool(res["structuredContent"].get("error_code"))
    case("AC4 partial failure names statements + error_code", ok, txt[:400])

    # AC6
    n = f"ac6-{uuid.uuid4().hex[:6]}"
    res = mcp.call("create_parent_with_child_approved", {"name": n, "qty": 5})
    sc = res["structuredContent"]
    first, run = sc.get("approval_id"), sc.get("run_id")
    ok = (sc.get("status") == "pending_approval" and bool(first)
          and count("e2e_parent", f"name='{n}'") == 0)
    detail = json.dumps(sc)[:200]
    second: str | None = None
    if ok:
        api.post(f"/v1/approvals/{first}/decide", json={"decision": "approve"}).raise_for_status()
        for _ in range(40):
            aid = _approval_id(mcp.call("get_write_status", {"run_id": run}))
            if aid and aid != first:
                second = aid
                break
            time.sleep(1)
        ok = (second is not None and count("e2e_parent", f"name='{n}'") == 1
              and count("e2e_child", f"parent_id={pid(n)}") == 0)
        detail += f" | after approve 1: second approval {'found' if second else 'MISSING'}"
    if ok:
        api.post(f"/v1/approvals/{second}/decide", json={"decision": "approve"}).raise_for_status()
        txt = ""
        for _ in range(40):
            txt = json.dumps(mcp.call("get_write_status", {"run_id": run}))
            if "succeeded" in txt:
                break
            time.sleep(1)
        ok = count("e2e_child", f"parent_id={pid(n)} AND qty=5") == 1
        detail += f" | final {txt[:200]}"
    case("AC6 approval per statement", ok, detail)

    # AC7: undoing statement 1 first is refused (409 undo_order), for RESTRICT and CASCADE FKs
    n = f"ac7r-{uuid.uuid4().hex[:6]}"
    run = mcp.call("create_parent_with_line", {"name": n, "qty": 1})["structuredContent"]["run_id"]
    r = undo(api, run_ids(api, run)["write_1"])
    case("AC7 undo statement 1 first (RESTRICT FK) -> 409 undo_order",
         r.status_code == 409 and "undo_order" in r.text and "later steps first" in r.text
         and count("e2e_parent", f"name='{n}'") == 1, f"{r.status_code} {r.text[:250]}")
    r = undo(api, run_ids(api, ac3_run)["write_1"])
    case("AC7 undo statement 1 first (CASCADE FK) -> 409 undo_order, child kept",
         r.status_code == 409 and "undo_order" in r.text
         and count("e2e_parent", f"name='{ac3_name}'") == 1
         and count("e2e_child", f"parent_id={pid(ac3_name)} AND qty=3") == 1,
         f"{r.status_code} {r.text[:250]}")
    n = f"ac7-{uuid.uuid4().hex[:6]}"
    run = mcp.call("create_parent_with_child", {"name": n, "qty": 2})["structuredContent"]["run_id"]
    steps = run_ids(api, run)
    r2, r1 = undo(api, steps["write_2"]), undo(api, steps["write_1"])
    case("AC7 undo 2 then 1 -> rows gone",
         r1.status_code == 200 and r2.status_code == 200
         and not r1.json()["conflicts"] and not r2.json()["conflicts"]
         and count("e2e_parent", f"name='{n}'") == 0, f"{r2.text[:150]} {r1.text[:150]}")

    # AC8
    n = f"ac8-{uuid.uuid4().hex[:6]}"
    psql(f"INSERT INTO public.e2e_parent(name) VALUES ('{n}')")
    i = pid(n)
    sc = mcp.call("delete_parent", {"id": i})["structuredContent"]
    gone = count("e2e_parent", f"id={i}") == 0
    r = undo(api, run_ids(api, sc["run_id"])["write"])
    back = count("e2e_parent", f"id={i} AND name='{n}'") == 1
    case("AC8 delete then undo re-inserts", gone and back and r.status_code == 200,
         f"{json.dumps(sc)[:150]} {r.text[:150]}")

    # cascade
    n = f"casc-{uuid.uuid4().hex[:6]}"
    mcp.call("create_parent_with_child", {"name": n, "qty": 4})
    i = pid(n)
    mcp.call("delete_parent", {"id": i})
    case("cascade delete removes parent and child",
         count("e2e_parent", f"id={i}") == 0 and count("e2e_child", f"parent_id={i}") == 0)


if __name__ == "__main__":
    raise SystemExit(main())
