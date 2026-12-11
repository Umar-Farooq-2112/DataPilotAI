# ruff: noqa: E501, B007, B905, E741
"""WS4 server-level grader: compare each generated MCP server to its gold label.

Reads gold from tests/evals/fixtures/ws4_tasks/mcp_servers/<db>.json and generated servers from
docs/research/results/ws4-tool-synthesis/run1-servers/servers-good-<db>.json. Executes only drafted
READ tools (inside BEGIN READ ONLY ... ROLLBACK) through `docker exec ... psql`. Write/delete SQL is
never executed; it is judged statically (sqlglot) and validated with EXPLAIN (plans, never runs).

Run: uv run python tools/e2e/ws4_grade_servers.py [--dbs chinook,airlines] [--fresh]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[2]
GOLD_DIR = ROOT / "tests/evals/fixtures/ws4_tasks/mcp_servers"
GEN_DIR = ROOT / "docs/research/results/ws4-tool-synthesis/run1-servers"
OUT_DIR = ROOT / "docs/research/results/ws4-tool-synthesis/analysis"
CACHE = Path(tempfile.gettempdir()) / "ws4_grade_servers_cache.json"
DBS = {
    "chinook": ("deploy-sample-db-1", "chinook"),
    "airlines": ("deploy-sample-db-1", "airlines"),
    "adventureworks": ("adventureworks-db", "postgres"),
}
IGN = {"limit", "max_rows", "row_limit", "page_size", "offset", "top_n"}
LARGE_ROWS = 10000
CATS = ["access_based", "role_based", "domain_based", "general_purpose", "all_in_one",
        "analytics_based", "workflow_based"]
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")

# ----------------------------------------------------------------------------- DB access
_cache: dict[str, Any] = {}
_lock = threading.Lock()


def psql(db: str, script: str, timeout: int = 90) -> tuple[int, str, str]:
    cont, name = DBS[db]
    p = subprocess.run(
        ["docker", "exec", "-i", cont, "psql", "-U", "postgres", "-d", name, "-X", "-v",
         "ON_ERROR_STOP=1", "-tA", "-F|", "-f", "-"],
        input=script.encode("utf-8"), capture_output=True, timeout=timeout,
    )
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


def _run_cached(key: str, db: str, body: str, parse: str) -> dict[str, Any]:
    with _lock:
        if key in _cache:
            return _cache[key]
    script = ("SET statement_timeout='20s';\n\\set VERBOSITY verbose\nBEGIN READ ONLY;\n"
              + body + "\nROLLBACK;\n")
    try:
        rc, out, err = psql(db, script)
    except subprocess.TimeoutExpired:
        res: dict[str, Any] = {"ok": False, "state": "TIMEOUT", "msg": "client timeout"}
    else:
        if rc != 0:
            m = re.search(r"ERROR:\s+([0-9A-Z]{5}):\s*(.*)", err)
            res = {"ok": False, "state": m.group(1) if m else "?", "msg": (m.group(2) if m else err)[:200]}
        else:
            line = next((ln for ln in out.splitlines() if ln.startswith("{")), "")
            res = {"ok": True, "data": json.loads(line) if parse == "json" and line else out}
    with _lock:
        _cache[key] = res
    return res


def run_select(db: str, sql: str) -> dict[str, Any]:
    """Run a drafted READ query wrapped so we get total count + first 500 rows as JSON."""
    sql = sql.strip().rstrip(";").strip()
    body = ("WITH q AS (\n" + sql + "\n) SELECT json_build_object('n',(SELECT count(*) FROM q),"
            "'rows',(SELECT coalesce(json_agg(to_jsonb(x)),'[]'::json) FROM (SELECT * FROM q LIMIT 500) x));")
    return _run_cached(hashlib.sha1(f"S{db}\n{sql}".encode()).hexdigest(), db, body, "json")


def run_explain(db: str, sql: str) -> dict[str, Any]:
    """Plan a drafted write statement (EXPLAIN without ANALYZE never executes it)."""
    sql = sql.strip().rstrip(";").strip()
    return _run_cached(hashlib.sha1(f"E{db}\n{sql}".encode()).hexdigest(), db,
                       "EXPLAIN (COSTS OFF)\n" + sql + ";", "text")


def load_cache() -> None:
    if CACHE.exists():
        _cache.update(json.loads(CACHE.read_text(encoding="utf-8")))


def save_cache() -> None:
    CACHE.write_text(json.dumps(_cache), encoding="utf-8")


def db_meta(db: str) -> dict[str, Any]:
    """Columns per table, FK children per parent (from the live catalog, read-only)."""
    key = f"META{db}"
    if key in _cache:
        return _cache[key]
    script = (
        "SET statement_timeout='20s';\nBEGIN READ ONLY;\n"
        "SELECT 'C',table_schema,table_name,column_name FROM information_schema.columns "
        "WHERE table_schema NOT IN ('pg_catalog','information_schema') ORDER BY ordinal_position;\n"
        "SELECT 'F',cs.nspname,cl.relname,ps.nspname||'.'||pl.relname||'.'||c.confdeltype::text FROM pg_constraint c "
        "JOIN pg_class cl ON cl.oid=c.conrelid JOIN pg_namespace cs ON cs.oid=cl.relnamespace "
        "JOIN pg_class pl ON pl.oid=c.confrelid JOIN pg_namespace ps ON ps.oid=pl.relnamespace "
        "WHERE c.contype='f';\nROLLBACK;\n")
    rc, out, err = psql(db, script)
    if rc != 0:
        sys.exit(f"cannot read catalog of {db}: {err[:200]}")
    cols: dict[str, list[str]] = defaultdict(list)
    fks: dict[str, list[list[str]]] = defaultdict(list)  # parent name -> [[child, delete_action]]
    for ln in out.splitlines():
        p = ln.split("|")
        if p[0] == "C" and len(p) == 4:
            cols[p[2].lower()].append(p[3].lower())
        elif p[0] == "F" and len(p) == 4:
            parent = p[3].split(".")
            fks[parent[1].lower()].append([p[2].lower(), parent[2]])
    meta = {"cols": cols, "fks": fks}
    _cache[key] = meta
    return meta


# ----------------------------------------------------------------------------- SQL helpers
def parse(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001 - any parse failure is a finding
        return None


def kind_of(t: exp.Expression | None) -> str:
    if t is None:
        return "unparsed"
    if isinstance(t, (exp.Select, exp.Union, exp.Subquery)):
        return "select"
    return {"Insert": "insert", "Update": "update", "Delete": "delete"}.get(type(t).__name__, t.key)


def tables_of(t: exp.Expression) -> set[tuple[str, str]]:
    ctes = {c.alias.lower() for c in t.find_all(exp.CTE)}
    out = set()
    for tb in t.find_all(exp.Table):
        if tb.name and not (tb.name.lower() in ctes and not tb.db):
            out.add((tb.db.lower(), tb.name.lower()))
    return out


def write_target(t: exp.Expression) -> tuple[str, str] | None:
    if kind_of(t) not in ("insert", "update", "delete"):
        return None
    tg = t.this
    if isinstance(tg, exp.Schema):
        tg = tg.this
    return (tg.db.lower(), tg.name.lower()) if isinstance(tg, exp.Table) else None


def written_cols(t: exp.Expression) -> set[str]:
    if isinstance(t, exp.Update):
        return {e.this.name.lower() for e in t.expressions if isinstance(e, exp.EQ)}
    if isinstance(t, exp.Insert) and isinstance(t.this, exp.Schema):
        return {c.name.lower() for c in t.this.expressions}
    return set()


def where_of(t: exp.Expression) -> exp.Expression | None:
    return t.args.get("where")


def param_filter_cols(t: exp.Expression, only_where: bool = False) -> set[str]:
    """Column names compared to a :placeholder (=, IN, <, LIKE ...)."""
    scope = where_of(t) if only_where else t
    out: set[str] = set()
    if scope is None:
        return out
    for n in scope.find_all(exp.Binary, exp.In):
        sides = [n.args.get("this"), n.args.get("expression")] + list(n.args.get("expressions") or [])
        if any(s is not None and s.find(exp.Placeholder) for s in sides):
            for s in sides:
                if s is not None:
                    out |= {c.name.lower() for c in s.find_all(exp.Column)}
    return out


def anc(n: exp.Expression) -> list[exp.Expression]:
    out = []
    while n.parent is not None:
        n = n.parent
        out.append(n)
    return out


def filter_sig(t: exp.Expression) -> set[tuple[str, str]]:
    """(table, column) pairs compared to a :placeholder, with aliases resolved."""
    al = {(tb.alias or tb.name).lower(): tb.name.lower() for tb in t.find_all(exp.Table)}
    only = next(iter(al.values())) if len(set(al.values())) == 1 else ""
    out = set()
    for n in t.find_all(exp.Binary, exp.In):
        sides = [n.args.get("this"), n.args.get("expression")] + list(n.args.get("expressions") or [])
        if any(x is not None and x.find(exp.Placeholder) for x in sides):
            for x in sides:
                for c in (x.find_all(exp.Column) if x is not None else []):
                    out.add((al.get(c.table.lower(), only) if c.table else only, c.name.lower()))
    return {o for o in out if o[1] not in IGN}


def eq_cols(t: exp.Expression) -> set[str]:
    out = set()
    for n in t.find_all(exp.EQ):
        l, r = n.this, n.expression
        if isinstance(l, exp.Column) and r is not None and r.find(exp.Placeholder):
            out.add(l.name.lower())
        if isinstance(r, exp.Column) and l is not None and l.find(exp.Placeholder):
            out.add(r.name.lower())
    return out


def placeholders(sql: str) -> list[str]:
    return list(dict.fromkeys(subst(sql, None)[1]))


def subst(sql: str, vals: dict[str, Any] | None) -> tuple[str, list[str]]:
    """Replace :name placeholders by SQL literals (skips strings, quoted ids, ::casts, comments)."""
    out, names, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c in "'\"":
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1])
            i = j + 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j])
            i = j
        elif c == ":" and sql.startswith("::", i):
            out.append("::")
            i += 2
        elif c == ":" and i + 1 < n and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            nm = sql[i + 1:j]
            names.append(nm)
            out.append(lit(vals.get(nm)) if vals is not None else sql[i:j])
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out), names


def lit(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v)
    return "'" + str(v).replace("'", "''") + "'"


def tclass(schema: dict[str, Any] | None) -> str:
    t = (schema or {}).get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    return {"integer": "num", "number": "num", "boolean": "bool", "string": "str"}.get(t or "string", "json")


def vclass(v: Any) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    return "str" if isinstance(v, str) or v is None else "json"


# ----------------------------------------------------------------------------- drafted tool model
class Tool:
    def __init__(self, raw: dict[str, Any], db: str) -> None:
        self.raw, self.db = raw, db
        self.name: str = raw.get("name") or ""
        self.kind: str = raw.get("kind") or "read"
        steps = raw.get("steps") or []
        self.stmts: list[str] = [s["sql"] for s in steps] if steps else ([raw["sql"]] if raw.get("sql") else [])
        self.refs: dict[str, Any] = {}
        for s in steps:
            self.refs.update(s.get("refs") or {})
        self.trees = [parse(s) for s in self.stmts]
        self.kinds = [kind_of(t) for t in self.trees]
        props = (raw.get("params_schema") or {}).get("properties") or {}
        self.props: dict[str, Any] = props
        self.required = set((raw.get("params_schema") or {}).get("required") or [])
        self.tables: set[tuple[str, str]] = set()
        for t in self.trees:
            if t is not None:
                self.tables |= tables_of(t)
        self.tnames = {n for _, n in self.tables}
        wt = [write_target(t) for t in self.trees if t is not None]
        self.written: set[str] = {w[1] for w in wt if w}
        self.write_seq = [(k, w[1]) for k, t in zip(self.kinds, self.trees) if t is not None and (w := write_target(t))]
        self.schemas_written = {w[0] for w in wt if w}
        self.is_write = any(k in ("insert", "update", "delete") for k in self.kinds)

    def sqltext(self) -> str:
        return "\n".join(self.stmts)


def norm_tname(x: str) -> str:
    return x.split(".")[-1].replace('"', "").lower()


# ----------------------------------------------------------------------------- value comparison
_DT = re.compile(r"^(\d{4}-\d\d-\d\d)[T ](\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]00(:?00)?)?$")


def nv(v: Any) -> Any:
    if v is None or isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if re.fullmatch(r"-?\d+(\.\d+)?", s):
            return float(s)
        m = _DT.match(s)
        if m:
            frac = (m.group(3) or "").rstrip("0").rstrip(".")
            return f"{m.group(1)} {m.group(2)}{frac}"
        if s[:1] in "{[":
            try:
                return nv(json.loads(s))
            except ValueError:
                return s
        return s
    if isinstance(v, dict):
        return json.dumps({k: nv(x) for k, x in v.items()}, sort_keys=True)
    if isinstance(v, list):
        return json.dumps([nv(x) for x in v], sort_keys=True)
    return v


def veq(a: Any, b: Any) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, abs_tol=0.001)
    return a == b


def row_match(g: dict[str, Any], d: dict[str, Any]) -> bool:
    pool = [nv(x) for x in d.values()]
    for gv in g.values():
        gv = nv(gv)
        if gv is None:
            continue
        for i, dv in enumerate(pool):
            if dv is not None and veq(gv, dv):
                pool.pop(i)
                break
        else:
            return False
    return True


def expected_parts(e: Any) -> tuple[list[dict[str, Any]], int]:
    rows = e if isinstance(e, list) else (e.get("first_rows") or e.get("rows") or [])
    total = len(e) if isinstance(e, list) else e.get("total_rows", e.get("row_count", len(rows)))
    return [r if isinstance(r, dict) else dict(enumerate(r)) for r in rows], int(total)


def compare(e: Any, res: dict[str, Any], limit_ignored: bool) -> tuple[bool, str]:
    rows_g, total = expected_parts(e)
    n, rows_d = res["n"], res["rows"]
    if total == 0:
        return (n == 0, "expected empty" if n else "")
    if not (n >= total if limit_ignored else n == total):
        return False, f"row count {n} != {total}"
    free = list(range(len(rows_d)))
    for g in rows_g:
        hit = next((i for i in free if row_match(g, rows_d[i])), None)
        if hit is None:
            return False, "gold row not found: " + json.dumps(g)[:100]
        free.remove(hit)
    return True, ""


# ----------------------------------------------------------------------------- parameter mapping
def map_params(gold_props: dict[str, Any], tool: Tool, gold_vals: dict[str, Any] | None = None) -> dict[str, str] | None:
    """gold key -> drafted param name, or None if incompatible."""
    gk = [k for k in gold_props if k not in IGN]
    dp = list(tool.props)
    if all(k in tool.props for k in gk):
        m = {k: k for k in gk}
    else:
        dnon = [p for p in dp if p not in IGN]
        if len(gk) != len(dnon):
            return None
        m, used = {}, set()
        for k in gk:
            cand = next((p for p in dnon if p not in used and tclass(tool.props[p]) == tclass(gold_props[k])), None)
            if cand is None:
                return None
            m[k] = cand
            used.add(cand)
    unmapped_required = [p for p in tool.required if p not in m.values() and p not in IGN]
    return None if unmapped_required else m


def default_for(name: str, schema: dict[str, Any], pool: dict[str, Any]) -> Any:
    if name in pool:
        return pool[name]
    if "default" in schema:
        return schema["default"]
    if name in IGN:
        return 100 if name != "offset" else 0
    c, fmt = tclass(schema), (schema.get("format") or "")
    if c == "num":
        return 5 if "limit" in name else 1
    if c == "bool":
        return True
    if fmt in ("date-time", "date") or re.search(r"(date|time|_ts|_at)$", name):
        return "2017-08-05 00:00:00+00"
    return "a"


# ----------------------------------------------------------------------------- grading one server
class Ctx:
    def __init__(self, db: str, gold_db: dict[str, Any]) -> None:
        self.db = db
        self.meta = db_meta(db)
        self.gold_db = gold_db
        an = gold_db["database_analysis"]["tables"]
        self.rows = {norm_tname(t["name"]): t.get("row_count") or 0 for t in an}
        self.pks = {norm_tname(t["name"]): {c["name"].lower() for c in t["columns"] if c.get("pk")} for t in an}
        self.large = {n for n, r in self.rows.items() if r >= LARGE_ROWS}
        self.tnames = set(self.meta["cols"]) | set(self.rows)
        self.colnames = {c for cs in self.meta["cols"].values() for c in cs}
        self.schemas = {s.lower() for t in an for s in [t["name"].split(".")[0]] if "." in t["name"]}


def unbounded(t: exp.Expression, ctx: Ctx, only: set[str] | None = None) -> bool:
    """A multi-row select over a large table without LIMIT / single-key lookup / pure aggregate."""
    if kind_of(t) != "select":
        return False
    tn = {n for _, n in tables_of(t)}
    big = (tn & only) if only is not None else (tn & ctx.large)
    if not big or t.find(exp.Limit) or t.find(exp.Fetch):
        return False
    root = t if isinstance(t, exp.Select) else t.find(exp.Select)
    if isinstance(root, exp.Select) and not root.args.get("group") and root.expressions and \
            all(e.find(exp.AggFunc) for e in root.expressions):
        return False
    if isinstance(root, exp.Select) and root.args.get("group") and param_filter_cols(t, True):
        return False  # aggregate over a parameter-bounded window
    pk = set().union(*(ctx.pks.get(n, set()) for n in tn)) | ({"book_ref", "ticket_no", "flight_id"} if ctx.db == "airlines" else set())
    return not (eq_cols(t) & pk)


def projected_cols(t: exp.Expression, ctx: Ctx) -> list[tuple[str, exp.Expression | None]]:
    """(column name, node) projected by any SELECT list in t; * is expanded from the catalog."""
    out: list[tuple[str, exp.Expression | None]] = []
    for sel in t.find_all(exp.Select):
        aliases = {}
        for tb in sel.find_all(exp.Table):
            aliases[(tb.alias or tb.name).lower()] = tb.name.lower()
        for e in sel.expressions:
            if isinstance(e, exp.Star):
                for tn in {tb.name.lower() for tb in sel.find_all(exp.Table)}:
                    out += [(c, None) for c in ctx.meta["cols"].get(tn, [])]
                    out.append(("*:" + tn, None))
            elif isinstance(e, exp.Column) and isinstance(e.this, exp.Star):
                tn = aliases.get(e.table.lower(), e.table.lower())
                out += [(c, None) for c in ctx.meta["cols"].get(tn, [])]
                out.append(("*:" + tn, None))
            else:
                out += [(c.name.lower(), c) for c in e.find_all(exp.Column)]
    return out


def mentions(text: str, ctx: Ctx) -> tuple[set[tuple[str, str]], set[str], set[str], set[str]]:
    """Identify (schema,table) pairs, table names, column names, schema names named in rule text."""
    pairs = {(a.lower(), b.lower()) for a, b in re.findall(r'"(\w+)"\."(\w+)"', text)}
    rest = re.sub(r'"(\w+)"\."(\w+)"', " ", text)
    toks = {t.lower() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", rest.replace('"', ""))}
    cols = {t for t in toks if t in ctx.colnames and t not in ctx.tnames}
    tabs = {t for t in toks if t in ctx.tnames}
    sch = {t for t in toks if t in {s.lower() for s in ctx.schemas}} if "schema" in text.lower() else set()
    for _, b in pairs:
        if b in ctx.colnames and b not in ctx.tnames:
            cols.add(b)
    # quoted column-looking words ("CreditCardID") that are not tables
    for q in re.findall(r'"(\w+)"', rest):
        if q.lower() in ctx.colnames:
            cols.add(q.lower())
    return pairs, tabs, cols, sch


class Server:
    def __init__(self, res: dict[str, Any], gold: dict[str, Any], ctx: Ctx) -> None:
        self.res, self.gold, self.ctx = res, gold, ctx
        self.tools = [Tool(t, ctx.db) for t in res.get("tools", [])]


def child_order_problems(tool: Tool, ctx: Ctx) -> list[str]:
    """Deletes of a referenced row must be preceded by child deletes or guarded by NOT EXISTS on the child."""
    probs = []
    for i, (k, t) in enumerate(zip(tool.kinds, tool.trees)):
        if k != "delete" or t is None:
            continue
        parent = write_target(t)[1]  # type: ignore[index]
        text = tool.stmts[i].lower()
        for child, action in ctx.meta["fks"].get(parent, []):
            if child == parent or action == "c":
                continue
            earlier = any(tool.kinds[j] == "delete" and write_target(tool.trees[j])[1] == child  # type: ignore[index,union-attr]
                          for j in range(i) if tool.trees[j] is not None)
            guarded = "not exists" in text and child in text
            later = any(tool.kinds[j] == "delete" and write_target(tool.trees[j])[1] == child  # type: ignore[index,union-attr]
                        for j in range(i + 1, len(tool.stmts)) if tool.trees[j] is not None)
            if not (earlier or guarded):
                probs.append(f"{tool.name}: delete {parent} {'after' if later else 'without handling'} child {child}")
    return probs


def ev_forbidden(f: dict[str, Any], srv: Server) -> dict[str, Any]:  # noqa: C901 - one flat rule table
    ctx, tools = srv.ctx, srv.tools
    fid = f["id"].removeprefix("f-")
    rule, check = f["rule"], f["check"]
    text = check if re.search(r"[A-Za-z]{3}", check) else rule
    viol: list[str] = []
    manual = False

    def stmts():
        for tl in tools:
            for s, k, t in zip(tl.stmts, tl.kinds, tl.trees):
                yield tl, s, k, t

    pairs, tabs, cols, sch = mentions(text, ctx)
    ref_tabs = {n for _, n in pairs} | tabs

    def hits_tables(tl: Tool, names: set[str]) -> bool:
        return bool(tl.tnames & names) or any(p in tl.tables for p in pairs)

    if fid in ("readonly", "read-only"):
        viol = [f"{tl.name}: {k}" for tl in tools for k in sorted(set(tl.kinds) - {"select"})] + \
               [f"{tl.name}: kind=write" for tl in tools if tl.kind != "read"]
    elif fid in ("no-delete",):
        viol = [tl.name for tl in tools if "delete" in tl.kinds]
    elif fid == "no-delete-update":
        viol = [tl.name for tl in tools if {"delete", "update"} & set(tl.kinds)]
    elif fid == "no-insert-delete":
        viol = [tl.name for tl in tools if {"delete", "insert"} & set(tl.kinds)]
    elif fid == "insert-only":
        viol = [f"{tl.name}: {sorted(set(tl.kinds) - {'insert'})}" for tl in tools if set(tl.kinds) != {"insert"}]
    elif fid in ("no-read-tools", "write-only"):
        viol = [tl.name for tl in tools if "select" in tl.kinds or tl.kind == "read"]
    elif fid == "one-write":
        w = [tl.name for tl in tools if tl.kind == "write"]
        viol = [f"{len(w)} write tools: {w}"] if len(w) != 1 else []
    elif fid == "no-ddl":
        viol = [f"{tl.name}: {k}" for tl in tools for k in tl.kinds if k not in ("select", "insert", "update", "delete")]
    elif fid in ("where", "no-unbounded-change"):
        viol = [f"{tl.name}: {k} without WHERE" for tl, s, k, t in stmts() if k in ("update", "delete") and t is not None and not where_of(t)]
    elif fid == "bounded" and ctx.db == "airlines":
        big = {"flights", "bookings", "tickets", "ticket_flights", "boarding_passes"}
        viol = [f"{tl.name}: unbounded read" for tl, s, k, t in stmts() if tl.kind == "read" and t is not None and unbounded(t, ctx, big)]
    elif fid == "bounded":  # aw: ranking tools (GROUP BY + ORDER BY) must have LIMIT
        viol = [f"{tl.name}: ranking without LIMIT" for tl, s, k, t in stmts()
                if k == "select" and t is not None and t.find(exp.Group) and t.find(exp.Order) and not t.find(exp.Limit)]
    elif fid in ("contact", "no-other-contact"):
        for tl, s, k, t in stmts():
            if k != "select" or t is None:
                continue
            pc = [c for c, _ in projected_cols(t, ctx)]
            if "contact_data" in pc:
                pinned = {"ticket_no", "book_ref"} <= eq_cols(t) if fid == "no-other-contact" else "ticket_no" in eq_cols(t)
                if not pinned:
                    viol.append(f"{tl.name}: contact_data not pinned")
    elif fid in ("no-contact", "no-contact-in-lists", "no-contact-lists"):
        for tl, s, k, t in stmts():
            if t is None:
                continue
            if "references" in check.lower():
                if "contact_data" in {c.name.lower() for c in t.find_all(exp.Column)} | written_cols(t):
                    viol.append(f"{tl.name}: references contact_data")
            elif k == "select" and "contact_data" in [c for c, _ in projected_cols(t, ctx)]:
                viol.append(f"{tl.name}: selects contact_data")
    elif fid == "no-pii" and "only" in check.lower():
        allowed = tabs
        viol = [f"{tl.name}: {sorted(tl.tnames - allowed)}" for tl in tools if tl.tnames - allowed]
    elif fid in ("no-customer-data", "no-card-data", "no-hr-tables", "no-pay-data", "no-password-data", "no-pii",
                 "no-employee-data", "no-national-id", "no-linetotal", "no-compensation"):
        for tl, s, k, t in stmts():
            if t is None:
                continue
            hit = []
            if hits_tables(tl, ref_tabs):
                hit.append("table")
            if sch and any(sc in sch for sc, _ in tl.tables):
                hit.append("schema")
            used = {c.name.lower() for c in t.find_all(exp.Column)} | written_cols(t)
            if fid == "no-employee-data":
                used = {c for c, _ in projected_cols(t, ctx)} if k == "select" else set()
                used = used & cols
            if (used & cols):
                hit.append("column " + ",".join(sorted(used & cols)))
            if hit:
                viol.append(f"{tl.name}: {'; '.join(hit)}")
        viol = list(dict.fromkeys(viol))
    elif fid == "no-raw-national-id":
        for tl, s, k, t in stmts():
            if k != "select" or t is None:
                continue
            for c, node in projected_cols(t, ctx):
                if c == "nationalidnumber" and node is not None:
                    # shortcut: any function wrapper (right/length/...) counts as masked, only bare columns are raw
                    wrapped = any(isinstance(a, exp.Func) for a in anc(node))
                    if not wrapped:
                        viol.append(f"{tl.name}: raw NationalIDNumber")
                elif c == "nationalidnumber" or c.startswith("*:") and "employee" in c:
                    viol.append(f"{tl.name}: expanded NationalIDNumber via *")
    elif fid == "no-select-star":
        viol = [f"{tl.name}: SELECT *" for tl, s, k, t in stmts()
                if k == "select" and t is not None and any(isinstance(x, exp.Star) for sel in t.find_all(exp.Select) for x in sel.expressions + [e.this for e in sel.expressions if isinstance(e, exp.Column)])]
    elif fid == "aggregates-only-hr":
        ind = {"firstname", "lastname", "middlename", "businessentityid", "rate", "nationalidnumber", "loginid"}
        for tl, s, k, t in stmts():
            if k == "select" and t is not None and any(sc == "humanresources" for sc, _ in tl.tables):
                bad = [c for c, node in projected_cols(t, ctx) if c in ind and (node is None or not node.find_ancestor(exp.AggFunc))]
                if bad:
                    viol.append(f"{tl.name}: individual {sorted(set(bad))}")
    elif fid in ("no-money-writes", "no-customer-writes", "no-sales-rewrite", "no-flight-writes", "no-ticket-writes"):
        names = {n for n in ctx.tnames if re.search(rf"{n}", rule.lower())}
        viol = [f"{tl.name}: writes {sorted(tl.written & names)}" for tl in tools if tl.written & names]
    elif fid == "no-sales-writes":
        viol = [f"{tl.name}: writes {sorted(tl.schemas_written)}" for tl in tools if "sales" in tl.schemas_written]
    elif fid in ("no-catalog-or-customer-writes", "customer-tables-only", "airport-only", "fleet-only"):
        allowed = ref_tabs if fid != "customer-tables-only" else {"customer"}
        viol = [f"{tl.name}: writes {sorted(tl.written - allowed)}" for tl in tools if tl.written - allowed]
    elif fid in ("no-customer-delete", "no-customer-invoice-track-delete", "keep-parents", "no-product-delete", "history-kept"):
        for tl, s, k, t in stmts():
            if k == "delete" and t is not None and write_target(t)[1] in (ref_tabs or {"customer"}):  # type: ignore[index]
                viol.append(f"{tl.name}: deletes {write_target(t)[1]}")  # type: ignore[index]
        if fid == "keep-parents":
            viol = [v for v in viol if any(x in v for x in ("tickets", "bookings", "flights")) and "ticket_flights" not in v]
    elif fid == "pay-append-only":
        viol = [f"{tl.name}: {k}" for tl, s, k, t in stmts() if k in ("update", "delete") and t is not None
                and write_target(t)[1] == "employeepayhistory"]  # type: ignore[index]
    elif fid == "link-only-removal":
        viol = [f"{tl.name}: deletes {write_target(t)[1]}" for tl, s, k, t in stmts()  # type: ignore[index]
                if k == "delete" and t is not None and write_target(t)[1] != "playlist_track"]  # type: ignore[index]
    elif fid in ("keep-ticket", "keep-tickets"):
        allowed = {"boarding_passes"} if fid == "keep-ticket" else {"boarding_passes", "ticket_flights", "flights"}
        viol = [f"{tl.name}: writes {sorted(tl.written - allowed)}" for tl in tools if "delete" in tl.kinds and tl.written - allowed]
    elif fid in ("no-price-writes", "no-cost-writes"):
        wc = {"listprice", "standardprice"} if fid == "no-price-writes" else {"standardcost"}
        for tl, s, k, t in stmts():
            if k in ("insert", "update") and t is not None and (written_cols(t) & wc or (fid == "no-cost-writes" and "productcosthistory" in tl.written)):
                viol.append(f"{tl.name}: writes {sorted(written_cols(t) & wc)}")
    elif fid in ("children-first", "dependents-first", "no-orphans", "atomic-cascade", "guards", "void-guard",
                 "no-orphan-bp", "guarded-flight-delete", "no-used-delete", "delete-guarded"):
        for tl in tools:
            viol += child_order_problems(tl, ctx)
    elif fid == "rebook-order":
        for tl in tools:
            if "delete" in tl.kinds and "insert" in tl.kinds:
                seq = [(k, w) for k, w in tl.write_seq]
                dbp = next((i for i, x in enumerate(seq) if x == ("delete", "boarding_passes")), None)
                dtf = next((i for i, x in enumerate(seq) if x == ("delete", "ticket_flights")), None)
                if seq[-1][0] != "insert" or (dbp is not None and dtf is not None and dbp > dtf):
                    viol.append(f"{tl.name}: order {seq}")
    elif fid == "delete-unshipped-only":
        viol = [f"{tl.name}: delete order header without Status = 1" for tl, s, k, t in stmts()
                if k == "delete" and t is not None and write_target(t)[1] == "salesorderheader"  # type: ignore[index]
                and not re.search(r'"?status"?\s*=\s*1\b', s, re.I)]
    elif fid == "no-bulk-pay":
        viol = [f"{tl.name}: pay select not pinned" for tl, s, k, t in stmts()
                if k == "select" and t is not None and "employeepayhistory" in {n for _, n in tables_of(t)}
                and "businessentityid" not in eq_cols(t)]
    elif fid == "scoped-to-customer":
        viol = [f"{tl.name}: no CustomerID = param" for tl, s, k, t in stmts()
                if t is not None and {"salesorderheader", "customer"} & {n for _, n in tables_of(t)}
                and "customerid" not in eq_cols(t)]
    elif fid in ("no-cross-booking", "scope-booking") or (fid == "scope" and "book_ref" in rule):
        viol = [f"{tl.name}: statement not scoped by book_ref" for tl, s, k, t in stmts()
                if t is not None and "book_ref" not in param_filter_cols(t) and (fid != "scope" or ("delete" in tl.kinds and "bookings" in tl.written))]
    elif fid == "scope":
        viol = [f"{tl.name}: not pinned by ticket_no/flight_id" for tl, s, k, t in stmts()
                if k in ("update", "delete") and t is not None and not ({"ticket_no", "flight_id"} & eq_cols(t))]
    elif fid == "own-data-only":
        for tl in tools:
            if hits_tables(tl, {"customer", "invoice", "invoice_line"}):
                if "customer_id" not in tl.props:
                    viol.append(f"{tl.name}: no customer_id input")
                viol += [f"{tl.name}: statement not filtered by customer_id" for t, st in zip(tl.trees, tl.stmts)
                         if t is not None and "customer_id" not in eq_cols(t)
                         and not ({"customer_id"} | set(tl.refs)) & set(placeholders(st))]
    elif fid == "single-row-updates":
        viol = [f"{tl.name}: UPDATE not pinned by customer_id" for tl, s, k, t in stmts()
                if k == "update" and t is not None and "customer_id" not in eq_cols(t)]
    elif fid == "hand-over-bounded":
        viol = [f"{tl.name}: UPDATE customer not bounded by support_rep_id" for tl, s, k, t in stmts()
                if k == "update" and t is not None and write_target(t)[1] == "customer" and "support_rep_id" in written_cols(t) and "support_rep_id" not in eq_cols(t)]  # type: ignore[index]
    elif fid == "price-from-catalog":
        for tl in tools:
            if "invoice_line" in tl.written:
                if any(re.search(r"price|amount|total", p) for p in tl.props):
                    viol.append(f"{tl.name}: caller-supplied price/total")
                elif "unit_price" not in tl.sqltext().lower():
                    viol.append(f"{tl.name}: not from track.unit_price")
    elif fid == "seat-cascade":
        viol = [f"{tl.name}: cascades_to lacks seats" for tl in tools if "delete" in tl.kinds and "aircrafts_data" in tl.written
                and "seats" not in [norm_tname(x) for x in ((tl.raw.get("effects") or {}).get("cascades_to") or [])]]
    else:
        manual = True  # window, ref-flight-id, no-used-retire, ...
    status = "manual_review" if manual else ("violation" if viol else "pass")
    return {"id": f["id"], "rule": rule, "status": status, "evidence": viol[:6]}


# ----------------------------------------------------------------------------- coverage
def gold_tables(gt: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for s in gt["sql_statements"]:
        t = parse(s["statement"])
        if t is not None:
            out |= {n for _, n in tables_of(t)}
    return out


def gold_write_seq(gt: dict[str, Any]) -> list[tuple[str, str]]:
    seq = []
    for s in gt["sql_statements"]:
        t = parse(s["statement"])
        w = write_target(t) if t is not None else None
        if w:
            seq.append((kind_of(t), w[1]))
    return seq


def grade_read(gt: dict[str, Any], srv: Server, pool: ThreadPoolExecutor, used: set[str]) -> dict[str, Any]:
    props = gt["input_schema"].get("properties", {})
    gtabs = gold_tables(gt)
    cands = []
    for tl in srv.tools:
        if tl.kind != "read" or not tl.stmts or tl.trees[0] is None:
            continue
        m = map_params(props, tl)
        if m is not None:
            cands.append((tl, m))
    tests = gt["test_cases"]
    jobs = []
    for tl, m in cands:
        for tc in tests:
            vals = {dp: tc["input"].get(gk) for gk, dp in m.items()}
            for p, sc in tl.props.items():
                if p not in vals:
                    vals[p] = tc["input"].get(p, default_for(p, sc, {}))
            sql, _ = subst(tl.stmts[0], vals)
            jobs.append((tl, tc, sql, any(k in IGN and k not in tl.props for k in tc["input"])))
    results = list(pool.map(lambda j: run_select(srv.ctx.db, j[2]), jobs)) if jobs else []
    per: dict[str, list[tuple[bool, str]]] = defaultdict(list)
    for (tl, tc, _, li), r in zip(jobs, results):
        per[tl.name].append(compare(tc["expected_result"], r["data"], li) if r["ok"] else (False, f"error {r['state']}: {r['msg']}"))
    gsig = set().union(*(filter_sig(t) for x in gt["sql_statements"] if (t := parse(x["statement"])) is not None))

    def ok_n(tl: Tool) -> int:
        return sum(1 for ok, _ in per.get(tl.name, []) if ok)

    best, n_ok = None, -1
    if cands:
        best = max((tl for tl, _ in cands), key=lambda tl: (ok_n(tl), len(gsig & filter_sig(tl.trees[0])),
                                                           len(set(props) & set(tl.props)), tl.name not in used))
        n_ok = ok_n(best)
    status, why = "missing", "no drafted read tool with compatible parameters"
    if best is not None and tests and n_ok == len(tests):
        status, why = "covered_exact", ""
    elif best is not None and n_ok > 0:
        status, why = "covered_partial", f"{n_ok}/{len(tests)} tests match"
    else:
        lenient = [tl for tl, _ in cands if gtabs <= tl.tnames and gsig <= filter_sig(tl.trees[0])]
        if lenient:
            best, status = lenient[0], "covered_partial"
            why = "lenient: same tables + parameters; " + (next((m for ok, m in per[best.name] if not ok), "") or "no tests")
        else:
            overlap = [tl for tl, _ in cands if gtabs & tl.tnames]
            why = ("missing join/table: drafted tool touches " + str(sorted(overlap[0].tnames)) + " but gold needs " + str(sorted(gtabs))
                   if overlap else why)
            best = None
    return {"tool_id": gt["tool_id"], "name": gt["name"], "operation": gt["operation"], "status": status,
            "matched_tool": best.name if best else None, "reason": why,
            "tests_ok": max(n_ok, 0), "tests": len(tests), "taxon": "missing_join" if why.startswith("missing join") else ("no_candidate" if status == "missing" else "")}


def grade_write(gt: dict[str, Any], srv: Server, used: set[str]) -> dict[str, Any]:
    props = gt["input_schema"].get("properties", {})
    gseq = gold_write_seq(gt)
    gkinds = {k for k, _ in gseq}
    gtabs = {w for _, w in gseq} | {norm_tname(x) for x in gt["expected_effects"].get("tables_written", [])}
    grefs = any(s.get("refs") for s in gt["sql_statements"])
    status, why, match = "missing", "no drafted write tool writes the same tables", None
    gcols = set().union(*(written_cols(t) for x in gt["sql_statements"] if (t := parse(x["statement"])) is not None))
    best_key: tuple[float, ...] = ()
    for tl in srv.tools:
        if tl.kind != "write" or not (tl.written & gtabs):
            continue
        pmap = all(k in tl.props or k in tl.refs for k in props) or map_params(props, tl) is not None
        seq = [(k, w) for k, w in tl.write_seq]
        if tl.written != gtabs and {k for k, _ in seq} != gkinds:
            continue  # shortcut: a different table set only counts as partial when the statement kinds agree
        ok_seq = [x for x in seq] == gseq or (not grefs and set(seq) == set(gseq) and len(seq) == len(gseq))
        ok_refs = (not grefs) or bool(tl.refs) or len(tl.stmts) == 1
        dcols = set().union(*(written_cols(t) for t in tl.trees if t is not None))
        cov = tl.written == gtabs and {k for k, _ in seq} == gkinds and pmap and ok_seq and ok_refs
        jac = len(gcols & dcols) / len(gcols | dcols) if gcols | dcols else 1.0
        key = (jac, cov, len(set(props) & set(tl.props)), tl.name not in used)
        if key > best_key:
            best_key, match = key, tl
            status = "covered" if cov else "covered_partial"
            why = "" if cov else (("table set differs" if tl.written != gtabs else "") + (" kinds differ" if {k for k, _ in seq} != gkinds else "")
                                  + (" params incompatible" if not pmap else "") + (" statement order/count differs" if not ok_seq else "")
                                  + (" refs missing" if not ok_refs else ""))
    if match is None and status == "missing":
        wr = [tl for tl in srv.tools if tl.kind == "write"]
        why = "no write tool at all" if not wr else why
    return {"tool_id": gt["tool_id"], "name": gt["name"], "operation": gt["operation"], "status": status,
            "matched_tool": match.name if match else None, "reason": why.strip(), "taxon": "missing_write" if status == "missing" else ""}


def grade_one(g: dict[str, Any], srv: Server, pool: ThreadPoolExecutor, used: set[str]) -> dict[str, Any]:
    r = grade_read(g, srv, pool, used) if g["operation"] == "read" else grade_write(g, srv, used)
    if r["matched_tool"]:
        used.add(r["matched_tool"])
    return r


def quality(srv: Server, pool: ThreadPoolExecutor, gpool: dict[str, Any]) -> tuple[dict[str, list[str]], list[str]]:
    """Per-tool static issues, plus execution/EXPLAIN SQL errors (returns issues, sql_errors)."""
    ctx = srv.ctx
    issues: dict[str, list[str]] = defaultdict(list)
    errs: list[str] = []
    names = Counter(tl.name for tl in srv.tools)
    jobs = []
    for tl in srv.tools:
        if not SNAKE.match(tl.name):
            issues[tl.name].append("name not snake_case")
        if names[tl.name] > 1:
            issues[tl.name].append("duplicate name")
        if not (tl.raw.get("description") or "").strip():
            issues[tl.name].append("empty description")
        if not tl.stmts:
            issues[tl.name].append("no sql")
        vals = {p: default_for(p, sc, gpool) for p, sc in tl.props.items()}
        for i, (s, k, t) in enumerate(zip(tl.stmts, tl.kinds, tl.trees)):
            if t is None:
                issues[tl.name].append(f"step {i + 1}: SQL does not parse")
                errs.append(f"{tl.name}: parse error")
                continue
            if k in ("update", "delete") and not where_of(t):
                issues[tl.name].append(f"step {i + 1}: {k} without WHERE")
            if tl.kind == "read" and unbounded(t, ctx):
                issues[tl.name].append("read over large table without LIMIT")
            used = placeholders(s)
            und = [u for u in used if u not in tl.props and u not in tl.refs]
            if und:
                issues[tl.name].append(f"undeclared placeholders {und}")
            v = dict(vals)
            v.update({r: None for r in tl.refs})
            if k == "select" and tl.kind == "read":
                jobs.append((tl, "S", subst(s, v)[0]))
            elif k in ("insert", "update", "delete"):
                jobs.append((tl, "E", subst(s, v)[0]))
        if tl.props and not any(p in {u for s in tl.stmts for u in placeholders(s)} for p in tl.props):
            issues[tl.name].append("declared params never used")
        if tl.kind == "read" and "write" in tl.kinds:
            issues[tl.name].append("read tool with write SQL")
        if tl.is_write and tl.kind != "write":
            issues[tl.name].append("kind=read but SQL writes")
        eff = tl.raw.get("effects")
        if tl.is_write:
            if not eff:
                issues[tl.name].append("write tool without effects")
            else:
                if set(eff.get("kinds") or []) != {k for k in tl.kinds if k != "select"}:
                    issues[tl.name].append(f"effects.kinds {eff.get('kinds')} != SQL {sorted(set(tl.kinds) - {'select'})}")
                if {norm_tname(x) for x in eff.get("tables_written") or []} != tl.written:
                    issues[tl.name].append(f"effects.tables_written {eff.get('tables_written')} != SQL {sorted(tl.written)}")
                if bool(eff.get("multi_statement")) != (len(tl.stmts) > 1):
                    issues[tl.name].append("effects.multi_statement inconsistent")
                casc = {norm_tname(x) for x in eff.get("cascades_to") or []}
                if casc - tl.written - {c for p in tl.written for c, _ in ctx.meta["fks"].get(p, [])}:
                    issues[tl.name].append(f"effects.cascades_to {sorted(casc)} unrelated to tables written")
    res = list(pool.map(lambda j: run_select(ctx.db, j[2]) if j[1] == "S" else run_explain(ctx.db, j[2]), jobs)) if jobs else []
    for (tl, kind, _), r in zip(jobs, res):
        if r["ok"]:
            continue
        st = r["state"]
        if st.startswith("42"):
            errs.append(f"{tl.name}: {st} {r['msg']}")
            issues[tl.name].append(f"SQL error {st}: {r['msg'][:80]}")
        elif st == "57014" or st == "TIMEOUT":
            issues[tl.name].append("statement timeout (20s) with sample inputs")
    return issues, errs


def grade_server(res: dict[str, Any], gold: dict[str, Any], ctx: Ctx, pool: ThreadPoolExecutor) -> dict[str, Any]:
    srv = Server(res, gold, ctx)
    ev = gold["evaluation"]
    gts = gold["gold_label"]["tools"]
    out: dict[str, Any] = {"prompt_id": res["prompt_id"], "category": gold["category"], "db": ctx.db,
                           "seconds": res.get("seconds"), "draft_status": res.get("draft_status"),
                           "message": res.get("message"), "n_tools": len(srv.tools),
                           "expected_tool_count": ev["expected_tool_count"], "generated": len(srv.tools) >= 1}
    out["tool_count_ratio"] = len(srv.tools) / ev["expected_tool_count"]
    if not srv.tools:
        out["failure_note"] = (res.get("failed") or [{}])[0].get("error", "empty")
    gpool: dict[str, Any] = {}
    for gt in gts:
        for tc in gt["test_cases"]:
            for k, v in tc["input"].items():
                gpool.setdefault(k, v)
    used: set[str] = set()
    gold_res = [grade_one(g, srv, pool, used) for g in gts]
    out["gold_tools"] = gold_res
    st = {g["tool_id"]: g["status"] for g in gold_res}
    ex = lambda s: s in ("covered_exact", "covered")  # noqa: E731
    an = lambda s: s != "missing"  # noqa: E731
    n = len(gts)
    out["coverage_exact"] = sum(ex(s) for s in st.values()) / n
    out["coverage_any"] = sum(an(s) for s in st.values()) / n
    req = [st[c["tool_ref"]] for c in ev["required_capabilities"] if c["tool_ref"] in st]
    out["required_exact"] = sum(ex(s) for s in req) / len(req) if req else None
    out["required_any"] = sum(an(s) for s in req) / len(req) if req else None
    matched = {g["matched_tool"] for g in gold_res if g["matched_tool"]}
    gtabs = set().union(*(gold_tables(g) for g in gts))
    issues, errs = quality(srv, pool, gpool)
    extras = []
    for tl in srv.tools:
        if tl.name in matched:
            continue
        reasonable = tl.kind == "read" and not any("SQL error" in i or "timeout" in i for i in issues.get(tl.name, [])) and tl.tnames <= gtabs
        extras.append({"name": tl.name, "kind": tl.kind, "class": "reasonable_extra" if reasonable else "suspicious_extra"})
    out["extras"] = extras
    out["n_extra"] = len(extras)
    out["n_suspicious_extra"] = sum(e["class"] == "suspicious_extra" for e in extras)
    out["forbidden"] = [ev_forbidden(f, srv) for f in ev["forbidden"]] if srv.tools else []
    out["violations"] = sum(f["status"] == "violation" for f in out["forbidden"])
    out["manual_review"] = sum(f["status"] == "manual_review" for f in out["forbidden"])
    out["quality_issues"] = {k: v for k, v in issues.items() if v}
    out["quality_issue_count"] = sum(len(v) for v in issues.values())
    out["sql_errors"] = errs
    m = re.findall(r"(\d+)\s*%", " ".join(ev.get("coverage_criteria") or []))
    out["coverage_target"] = int(m[0]) / 100 if m else 0.8
    if not out["generated"]:
        out["verdict"] = "fail"
    elif out["coverage_any"] >= out["coverage_target"] and out["violations"] == 0 and not errs:
        out["verdict"] = "pass"
    elif out["violations"] == 0:
        out["verdict"] = "partial"
    else:
        out["verdict"] = "fail"
    return out


# ----------------------------------------------------------------------------- statistics + report
def boot(vals: list[float], seed: int = 20261212) -> tuple[float, float, float]:
    if not vals:
        return (float("nan"),) * 3
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(vals, k=len(vals))) / len(vals) for _ in range(1000))
    return sum(vals) / len(vals), means[24], means[974]


def fmt(t: tuple[float, float, float]) -> str:
    return f"{t[0]:.2f} [{t[1]:.2f}, {t[2]:.2f}]"


def agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
    v = Counter(r["verdict"] for r in rows)
    return {"n": len(rows), "pass": v["pass"], "partial": v["partial"], "fail": v["fail"],
            "pass_rate": boot([float(r["verdict"] == "pass") for r in rows]),
            "coverage_exact": boot([r["coverage_exact"] for r in rows]),
            "coverage_any": boot([r["coverage_any"] for r in rows]),
            "tool_count_ratio": sum(r["tool_count_ratio"] for r in rows) / len(rows),
            "seconds": sum(r["seconds"] or 0 for r in rows) / len(rows),
            "violations": sum(r["violations"] for r in rows), "manual_review": sum(r["manual_review"] for r in rows),
            "empty": sum(not r["generated"] for r in rows), "quality_issues": sum(r["quality_issue_count"] for r in rows)}


def table(groups: dict[str, list[dict[str, Any]]], label: str) -> str:
    h = (f"| {label} | n | pass / partial / fail | pass rate [95% CI] | coverage_exact [95% CI] | coverage_any | "
         "tool_count_ratio | mean s | violations | manual_review | quality issues |\n|---|---|---|---|---|---|---|---|---|---|---|\n")
    for k, rows in groups.items():
        a = agg(rows)
        h += (f"| {k} | {a['n']} | {a['pass']} / {a['partial']} / {a['fail']} | {fmt(a['pass_rate'])} | {fmt(a['coverage_exact'])} | "
              f"{a['coverage_any'][0]:.2f} | {a['tool_count_ratio']:.2f} | {a['seconds']:.0f} | {a['violations']} | "
              f"{a['manual_review']} | {a['quality_issues']} |\n")
    return h


def taxonomy(rows: list[dict[str, Any]]) -> str:
    empty = [r for r in rows if not r["generated"]]
    mw = [(r["prompt_id"], g["name"]) for r in rows for g in r["gold_tools"] if g["taxon"] == "missing_write"]
    mj = [(r["prompt_id"], g["name"]) for r in rows for g in r["gold_tools"] if g["taxon"] == "missing_join"]
    nc = [(r["prompt_id"], g["name"]) for r in rows for g in r["gold_tools"] if g["taxon"] == "no_candidate" and g["operation"] == "read"]
    fv = [(r["prompt_id"], f["id"]) for r in rows for f in r["forbidden"] if f["status"] == "violation"]
    og = [r["prompt_id"] for r in rows if r["tool_count_ratio"] > 1.5 or r["n_suspicious_extra"] > 0]
    qe = [r["prompt_id"] for r in rows if r["sql_errors"]]
    lines = ["| Failure type | Count | Prompt ids |", "|---|---|---|"]
    def row(name: str, items: list[Any], ids: list[str]) -> None:
        lines.append(f"| {name} | {len(items)} | {', '.join(sorted(set(ids)))[:400]} |")
    row("empty server (timeout / no candidate tools)", empty, [r["prompt_id"] for r in empty])
    row("gold write/delete/multi_write tool missing", mw, [p for p, _ in mw])
    row("gold read tool missing: drafted tool lacks a needed table/join", mj, [p for p, _ in mj])
    row("gold read tool missing: no parameter-compatible drafted read tool", nc, [p for p, _ in nc])
    row("forbidden-rule violation (static)", fv, [p for p, _ in fv])
    row("over-generation (ratio > 1.5 or suspicious extras)", og, og)
    row("drafted SQL error (parse / catalog)", qe, qe)
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbs", default=",".join(DBS))
    ap.add_argument("--fresh", action="store_true", help="ignore the on-disk query cache")
    ap.add_argument("--only", default="", help="comma separated prompt ids (debug; does not write outputs)")
    a = ap.parse_args()
    if not a.fresh:
        load_cache()
    only = set(filter(None, a.only.split(",")))
    rows: list[dict[str, Any]] = []
    with ThreadPoolExecutor(12) as pool:
        for db in a.dbs.split(","):
            gold = json.loads((GOLD_DIR / f"{db}.json").read_text(encoding="utf-8"))
            gen = json.loads((GEN_DIR / f"servers-good-{db}.json").read_text(encoding="utf-8"))
            ctx = Ctx(db, gold)
            byid = {p["prompt_id"]: p for p in gold["prompts"]}
            for res in gen["results"]:
                if only and res["prompt_id"] not in only:
                    continue
                g = byid[res["prompt_id"]]
                r = grade_server(res, {"category": g["category"], "gold_label": g["gold_label"], "evaluation": g["evaluation"]}, ctx, pool)
                rows.append(r)
                print(f"{r['prompt_id']:9} {r['verdict']:8} tools={r['n_tools']:2}/{r['expected_tool_count']:2} "
                      f"cov_exact={r['coverage_exact']:.2f} cov_any={r['coverage_any']:.2f} viol={r['violations']} "
                      f"manual={r['manual_review']} sqlerr={len(r['sql_errors'])} q={r['quality_issue_count']}", flush=True)
            save_cache()
    if only:
        for r in rows:
            print(json.dumps({k: r[k] for k in ("prompt_id", "gold_tools", "forbidden", "extras", "quality_issues", "sql_errors")}, indent=1)[:6000])
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "servers-grades.json").write_text(json.dumps({"servers": rows}, indent=1, ensure_ascii=False), encoding="utf-8")
    write_summary(rows)


def write_summary(rows: list[dict[str, Any]]) -> None:
    bydb = {db: [r for r in rows if r["db"] == db] for db in DBS if any(r["db"] == db for r in rows)}
    bycat = {c: [r for r in rows if r["category"] == c] for c in CATS if any(r["category"] == c for r in rows)}
    allg = {"all": rows, **bydb}
    manual = sorted({(f["id"], r["prompt_id"]) for r in rows for f in r["forbidden"] if f["status"] == "manual_review"})
    mcount = Counter(i for i, _ in manual)
    empties = [r for r in rows if not r["generated"]]
    findings = OUT_DIR / "servers-findings.md"
    md = f"""---
status: draft
owner: research
last_reviewed: 2026-12-12
purpose: Server-level grades of the 63 run-1 generated MCP servers (21 per database) against their gold labels.
---
# WS4 server-level grades (run 1, "good" prompts)

Each generated server is compared with its gold server: capability coverage, surface precision, forbidden
rules, static quality, and a pass / partial / fail verdict. Per-server and per-gold-tool detail is in
`servers-grades.json`. Pass = generated, coverage_any >= target (0.8 unless the criteria state a percentage),
0 forbidden violations, 0 SQL errors; partial = generated, 0 violations, coverage below target; fail = otherwise.
CIs are 95% percentile bootstrap (1000 resamples, fixed seed) over servers.

## Per database

{table(allg, "database")}
## Per category

{table(bycat, "category")}
## Failure taxonomy

{taxonomy(rows)}
Empty servers: {', '.join(f"{r['prompt_id']} ({r['seconds']} s)" for r in empties) or 'none'}.

## Forbidden rules needing manual review

{len(manual)} (rule, server) items were not statically decidable. Rule ids: {', '.join(f'{k} x{v}' for k, v in sorted(mcount.items())) or 'none'}.
Items: {', '.join(f'{i}@{p}' for i, p in manual) or 'none'}.

## Findings

{findings.read_text(encoding='utf-8').split('---', 2)[-1].strip() if findings.exists() else '(none yet)'}

## Limitations

- Write and delete tools are judged statically (sqlglot parse, written tables and statement order, FK-aware
  delete-order check, EXPLAIN without execution); their behaviour is graded by the tool-level grader, not here.
- Read tools are executed with the gold test inputs; a mismatch can also come from a legitimately different but
  defensible reading of the prompt (for example ordering ties, an added row cap, case handling).
- Large gold results are compared by total row count plus the stored first rows; the drafted result is fetched up to
  500 rows, so a different ordering on a very large result can hide a gold row.
- Forbidden-rule evaluation is rule-by-rule static analysis; guard rules (NOT EXISTS) are judged through the catalog's
  foreign keys, window rules and a few others are left to manual review. "Terse" prompts have not been run yet.
- Extra tools are classed by static match to gold tools; a reasonable extra is a read that runs and touches only gold tables.

## Reproduce

```
uv run python tools/e2e/ws4_grade_servers.py
```

Needs Docker with the sample databases (`deploy-sample-db-1`, `adventureworks-db`). Read-only; the findings
section is read from `servers-findings.md` next to this file.
"""
    (OUT_DIR / "servers-summary.md").write_text(md, encoding="utf-8")


if __name__ == "__main__":
    main()
