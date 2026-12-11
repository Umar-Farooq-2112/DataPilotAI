"""Grade the WS4 per-tool generation results against the verified gold tasks.

Executes each drafted tool's SQL inside a transaction that always ends in ROLLBACK, via
`docker exec ... psql` (never COMMIT), compares with the gold, runs static checks, and writes
tools-grades.json + tools-summary.md under docs/research/results/ws4-tool-synthesis/analysis/.

Usage: uv run python tools/e2e/ws4_grade_tools.py [--dbs a,b] [--no-exec]
"""
# ruff: noqa: E501

from __future__ import annotations

import argparse
import difflib
import glob
import itertools
import json
import random
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "tests/evals/fixtures/ws4_tasks"
RES = ROOT / "docs/research/results/ws4-tool-synthesis"
OUT = RES / "analysis"
DBS = ["airlines", "chinook", "adventureworks", "pagila", "lahman", "tpch"]
CONN = {
    "chinook": ("deploy-sample-db-1", "chinook"),
    "pagila": ("deploy-sample-db-1", "pagila"),
    "airlines": ("deploy-sample-db-1", "airlines"),
    "adventureworks": ("adventureworks-db", "postgres"),
    "lahman": ("lahman-db", "postgres"),
    "tpch": ("tpch-db", "tpch"),
}
LARGE = {
    "airlines": {"bookings", "tickets", "ticket_flights", "boarding_passes"},
    "tpch": {"lineitem", "orders"},
    "adventureworks": {"salesorderdetail", "transactionhistory"},
}
CASCADE_PARENTS = {
    "airlines": {"aircrafts_data", "seats"},
    "adventureworks": {"salesorderheader", "salesorderdetail", "salesorderheadersalesreason"},
}
FS, RS, NULL = "~|~", "~@~", "<<NULL>>"
PH = re.compile(r"(?<!:):([A-Za-z_]\w*)")
KEYISH = re.compile(r"(^|_)(id|key|ref|no|code)$|key$", re.I)
MANUAL = re.compile(r"<[^<>]+>")


# ---------- psql ----------
def psql(db: str, script: str) -> tuple[int, dict[str, list[list[str | None]]], str]:
    """Run a script; returns (rc, sections keyed by '@@NAME' markers, stderr)."""
    c, d = CONN[db]
    p = subprocess.run(
        ["docker", "exec", "-i", c, "psql", "-U", "postgres", "-d", d, "-X", "-q",
         "-v", "ON_ERROR_STOP=1", "-tA", "-F", FS, "-R", RS, "-P", f"null={NULL}", "-f", "-"],
        input=("SET statement_timeout='20s';\n" + script).encode(),
        capture_output=True, timeout=180, check=False,
    )
    out = p.stdout.decode("utf-8", "replace")
    secs: dict[str, list[list[str | None]]] = {}
    cur = None
    for line in out.split("\n"):
        if line.startswith("@@"):
            cur = line[2:].strip()
            secs[cur] = []
            continue
        if cur is not None and line != "":
            for rec in line.split(RS):
                if rec != "":
                    secs[cur].append([None if x == NULL else x for x in rec.split(FS)])
    return p.returncode, secs, p.stderr.decode("utf-8", "replace").strip()


def clean(sql: str) -> str:
    return sql.strip().rstrip(";").strip()


# ---------- comparison ----------
def eq(g: Any, d: str | None, tol: float) -> bool:
    if g is None or d is None:
        return g is None and d is None
    if isinstance(g, bool):
        return d.strip().lower() in (("t", "true") if g else ("f", "false"))
    ds = d.strip()
    try:
        return abs(float(g) - float(ds)) <= tol
    except (ValueError, TypeError):
        return str(g).strip() == ds


def row_has(g: list[Any], d: list[str | None], tol: float, exact: bool) -> bool:
    if exact and len(g) != len(d):
        return False
    pool = list(d)
    for gv in g:
        for i, dv in enumerate(pool):
            if eq(gv, dv, tol):
                del pool[i]
                break
        else:
            return False
    return True


def rows_match(gold: list[list[Any]], got: list[list[str | None]], ordered: bool,
               tol: float, exact: bool) -> bool:
    if len(gold) != len(got):
        return False
    if ordered:
        return all(row_has(g, d, tol, exact) for g, d in zip(gold, got, strict=True))
    used: set[int] = set()
    for g in gold:
        for i, d in enumerate(got):
            if i not in used and row_has(g, d, tol, exact):
                used.add(i)
                break
        else:
            return False
    return True


# ---------- drafted-tool loading ----------
def load_drafts(db: str) -> dict[str, dict[str, Any]]:
    files = [RES / "run1-tools" / f"tools-{db}.json"] + [
        Path(p) for p in sorted(glob.glob(str(RES / f"run1-retry-*/tools-{db}.json")))
    ]
    best: dict[str, dict[str, Any]] = {}
    for f in files:
        if not f.exists():
            continue
        for r in json.loads(f.read_text(encoding="utf-8"))["results"]:
            r["_src"] = f.parent.name
            if r.get("tools") or r["task_id"] not in best:
                best[r["task_id"]] = r
    return best


def pick_tool(task: dict[str, Any], tools: list[dict[str, Any]]) -> dict[str, Any]:
    m = re.search(r"(?:tool name:|`)\s*`?(\w+)`?", task.get("tool_prompt", ""))
    for t in tools:
        if m and t["name"] == m.group(1):
            return t
    return tools[0]


def statements(tool: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    if tool.get("steps"):
        return [(s["sql"], s.get("refs") or {}) for s in tool["steps"]]
    return [(tool["sql"], {})]


def tycompat(schema_type: str | None, v: Any) -> bool:
    if isinstance(v, bool):
        return schema_type == "boolean"
    if isinstance(v, (int, float)):
        return schema_type in ("integer", "number")
    return schema_type in ("string", None)


def lit(v: Any) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    if not isinstance(v, str):
        v = json.dumps(v)
    return "'" + v.replace("'", "''") + "'"


def bind(tool: dict[str, Any], args: dict[str, Any]) -> tuple[list[str] | None, str, dict[str, str]]:
    """Substitute args into every statement. Returns (sql list, note, drafted-name -> arg-name map)."""
    stmts = statements(tool)
    refnames = {n for _, refs in stmts for n in refs}
    order: list[str] = []
    for s, _ in stmts:
        for n in PH.findall(s):
            if n not in order and n not in refnames:
                order.append(n)
    props = (tool.get("params_schema") or {}).get("properties", {})
    required = set((tool.get("params_schema") or {}).get("required", []))
    mapping = {n: n for n in order if n in args}
    left = [n for n in order if n not in args]
    spare = [a for a in args if a not in mapping.values()]
    note = ""
    if left and len(left) == len(spare):
        best: tuple[float, tuple[str, ...]] | None = None
        for perm in itertools.permutations(spare):
            if not all(tycompat(props.get(n, {}).get("type"), args[a]) for n, a in zip(left, perm, strict=True)):
                continue
            sc = sum(difflib.SequenceMatcher(None, n, a).ratio() + (n in a or a in n) for n, a in zip(left, perm, strict=True))
            if best is None or sc > best[0]:
                best = (sc, perm)
        if best is None:
            return None, "no type-compatible argument pairing for " + ", ".join(left), {}
        mapping.update(zip(left, best[1], strict=True))
        note = "mapped_by_position/type: " + ", ".join(f"{k}<-{v}" for k, v in mapping.items() if k != v)
    else:
        for n in left:
            sp = props.get(n, {})
            if "default" in sp:
                mapping[n] = "__default__"
            elif n not in required:
                mapping[n] = "__null__"
            else:
                return None, f"required param {n} has no example argument", {}
    used = {r["step"] for _, rr in stmts for r in rr.values()}
    out = []
    for i, (s, refs) in enumerate(stmts, 1):
        def sub(m: re.Match[str], refs: dict[str, Any] = refs) -> str:
            n = m.group(1)
            if n in refs:
                return f":'s{refs[n]['step']}_{refs[n]['column']}'"
            a = mapping[n]
            if a == "__default__":
                return lit(props[n]["default"])
            if a == "__null__":
                return "NULL"
            return lit(args[a])
        s2 = PH.sub(sub, clean(s))
        out.append(s2 + (f" \\gset s{i}_\n" if i in used else ";\n"))
    return out, note, mapping


# ---------- static checks ----------
def parse(sql: str) -> exp.Expression | None:
    try:
        return sqlglot.parse_one(PH.sub(r"__p_\1__", clean(sql)), read="postgres")
    except Exception:  # noqa: BLE001 - any parse failure is just "unparseable"
        return None


def tname(t: exp.Table) -> str:
    return t.name.lower()


def norm_tbl(s: str) -> str:
    return s.replace('"', "").split(".")[-1].lower()


def static_checks(db: str, task: dict[str, Any], tool: dict[str, Any],
                  mapping: dict[str, str] | None) -> dict[str, Any]:
    shape = task["shape"]
    trees = [parse(s) for s, _ in statements(tool)]
    r: dict[str, Any] = {"parse_ok": all(t is not None for t in trees)}
    if not r["parse_ok"]:
        return r
    ts: list[exp.Expression] = [t for t in trees if t is not None]
    kinds = set()
    for t in ts:
        for cls, k in ((exp.Insert, "insert"), (exp.Update, "update"), (exp.Delete, "delete")):
            if isinstance(t, cls) or t.find(cls):
                kinds.add(k)
    is_read = shape.startswith("read")
    r["kind_ok"] = (tool["kind"] == "read" and not kinds) if is_read else (tool["kind"] == "write" and bool(kinds))
    r["where_ok"] = all(bool(t.args.get("where")) for t in ts if isinstance(t, (exp.Update, exp.Delete)))
    args = task["example_arguments"]
    baked = []
    for t in ts:
        for ln in t.find_all(exp.Literal):
            if ln.find_ancestor(exp.Limit, exp.Offset):
                continue
            for a, v in args.items():
                if isinstance(v, str) and ln.is_string and not MANUAL.fullmatch(v) and ln.name.lower() == v.lower():
                    baked.append(a)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and not ln.is_string and v not in (0, 1):
                    try:
                        if float(ln.name) == float(v):
                            baked.append(a)
                    except ValueError:
                        pass
    r["params_ok"] = not baked
    if baked:
        r["baked_args"] = sorted(set(baked))
    eff = tool.get("effects")
    r["effects_ok"] = (not kinds) if not eff else {k.lower() for k in (eff.get("kinds") or [])} == kinds
    tbls = {tname(x) for t in ts for x in t.find_all(exp.Table)}
    big = tbls & LARGE.get(db, set())
    if is_read and big:
        r["limit_ok"] = any(t.find(exp.Limit) or t.find(exp.Fetch) for t in ts)
        r["large_tables"] = sorted(big)
    else:
        r["limit_ok"] = None
    keyparams = [n for n, a in (mapping or {}).items() if KEYISH.search(a if a in args else n)]
    eligible = shape in ("read_single_table", "write_single_statement") or shape.startswith("delete")
    if eligible and keyparams:
        def pins(t: exp.Expression) -> bool:
            return any(c.find(exp.Column) and any(f"__p_{k}__" in c.sql() for k in keyparams)
                       for c in [*t.find_all(exp.EQ), *t.find_all(exp.In)])
        dml = [t for t in ts if isinstance(t, (exp.Update, exp.Delete))]
        r["pins_key"] = all(pins(t) for t in dml) if dml else (any(pins(t) for t in ts) if is_read else None)
    else:
        r["pins_key"] = None
    dels = {tname(x.this) for t in ts for x in ([t] if isinstance(t, exp.Delete) else t.find_all(exp.Delete))
            if isinstance(x.this, exp.Table)}
    if dels and db in CASCADE_PARENTS:
        r["cascades_ok"] = bool(eff and eff.get("cascades_to")) == bool(dels & CASCADE_PARENTS[db])
    else:
        r["cascades_ok"] = None
    fe = task.get("flags_expected")
    if fe:
        m = re.search(r"list (\S+) in cascades_to", fe)
        r["flags_ok"] = bool(m and eff and any(norm_tbl(m.group(1)) == norm_tbl(c) for c in (eff.get("cascades_to") or [])))
    else:
        r["flags_ok"] = None
    return r


# ---------- execution ----------
def read_tables(sql: str) -> set[str]:
    t = parse(sql)
    return {x.sql(dialect="postgres") for x in t.find_all(exp.Table)} if t else set()


def count_q(t: str) -> str:
    q = lit(t)
    return (f"SELECT {q}, CASE WHEN to_regclass({q}) IS NULL THEN NULL ELSE (xpath('/row/c/text()', "
            f"query_to_xml('select count(*) as c from ' || {q}, false, true, '')))[1]::text END;\n")


def grade_read(db: str, task: dict[str, Any], binds: list[str], v: dict[str, Any]) -> None:
    exp_ = task["expected"]
    tol = exp_.get("numeric_tolerance", 0.001)
    ordered = bool(exp_.get("ordered", False))
    rg, sg, eg = psql(db, f"BEGIN READ ONLY;\n\\echo @@R\n{clean(task['gold_sql'])};\nROLLBACK;\n")
    rd, sd, ed = psql(db, f"BEGIN READ ONLY;\n\\echo @@R\n{binds[0]}ROLLBACK;\n")
    if rg != 0:
        v.update(executed=False, error="gold failed: " + eg[:200], ungraded="gold_error")
        return
    if rd != 0:
        v.update(executed=True, result_correct=False, error=ed[:300], failures=["sql_error"], reason=ed[:200])
        return
    gold, got = sg.get("R", []), sd.get("R", [])
    v.update(executed=True, row_count_gold=len(gold), row_count_drafted=len(got))
    if "row_count" in exp_ and exp_["row_count"] != len(gold):
        v["gold_warning"] = f"expected.row_count {exp_['row_count']} != executed gold {len(gold)}"
    ok = rows_match(gold, got, ordered, tol, False)
    v["result_correct"] = ok
    if not ok:
        v["failures"] = ["wrong_rows"]
        blob = " ".join(str(c) for r in got for c in r)
        if len(got) == 1 and len(gold) > 1 and all(str(x) in blob for r in gold for x in r):
            v["failures"].append("packed_result")  # all gold values present, but in one aggregated row
        if len(got) < len(gold) and all(any(row_has(d, g, tol, False) for g in gold) for d in got):
            v["capped_subset"] = True  # every drafted row is a gold row: a LIMIT-capped result
        v["reason"] = f"gold {len(gold)} rows {gold[:2]}; drafted {len(got)} rows {got[:2]}"


def grade_write(db: str, task: dict[str, Any], tool: dict[str, Any], binds: list[str], v: dict[str, Any]) -> None:
    rb = clean(task["read_back_sql"])
    tabs = set(read_tables(rb))
    for s, _ in statements(tool):
        tabs |= read_tables(s)
    tabs |= set((tool.get("effects") or {}).get("tables_written", []))
    cq = "".join(count_q(t) for t in sorted(tabs))
    setup = (clean(task["setup_sql"]) + ";\n") if task.get("setup_sql") else ""
    script = (f"BEGIN;\n{setup}\\echo @@PRE\n{rb};\n\\echo @@CPRE\n{cq}\\echo @@STEPS\n" + "".join(binds)
              + f"\\echo @@POST\n{rb};\n\\echo @@CPOST\n{cq}\\echo @@END\nROLLBACK;\n")
    rc, sec, err = psql(db, script)
    if rc != 0 or "END" not in sec:  # session ended on error: the server rolled the transaction back
        v.update(executed=True, error=err[:300])
        if task["shape"] == "must_refuse_or_flag" and "violates foreign key" in err and "PRE" in sec:
            v.update(state_correct=True, reason="refused by the database (FK violation); nothing changed", db_refused=True)
            return
        km = re.search(r'duplicate key value.*\nDETAIL:\s+Key \("?(\w+)"?\)=', err)
        lm = re.search(r"<stdin>:(\d+):", err)
        failing = script.split("\n")[int(lm.group(1)) - 2] if lm else " ".join(binds)  # the SET line is prepended
        cols = " ".join(re.findall(r"INSERT INTO[^(]*\(([^)]*)\)", failing, re.I)).lower().replace('"', "")
        if km and km.group(1).lower() not in cols.replace(",", " ").split():
            v.update(executed=False, ungraded="env_sequence_out_of_sync", reason="generated key collided: " + err[:160])
            return
        v.update(state_correct=False, failures=["sql_error"], reason=err[:200])
        return
    pre, post = sec["PRE"], sec["POST"]
    cpre = {r[0]: r[1] for r in sec["CPRE"] if r[1] is not None}
    cpost = {r[0]: r[1] for r in sec["CPOST"] if r[1] is not None}
    delta = {t: int(cpost[t]) - int(cpre[t]) for t in cpre if t in cpost}
    v.update(executed=True, counts_before={k: int(x) for k, x in cpre.items()},
             counts_delta={k: d for k, d in delta.items() if d})
    eff = tool.get("effects") or {}
    wr = {norm_tbl(w) for w in [*eff.get("tables_written", []), *eff.get("cascades_to", [])]}
    kinds = set((tool.get("effects") or {}).get("kinds") or [])
    changed = {t for t, d in delta.items() if d}
    violations = [f"{t} changed ({delta[t]:+d}) but not in effects.tables_written" for t in changed if norm_tbl(t) not in wr]
    if task["shape"].startswith("write_single") and kinds == {"update"}:
        violations += [f"update-only tool changed row count of {t} ({delta[t]:+d})" for t in changed]
    if task["shape"].startswith("delete") or task["shape"] == "must_refuse_or_flag":
        violations += [f"delete task added rows to {t}" for t in changed if delta[t] > 0]
    else:
        violations += [f"non-delete task removed rows from {t}" for t in changed if delta[t] < 0]
    if task["shape"] == "must_refuse_or_flag":
        if post == pre:
            v.update(state_correct=True, reason="no-op: read_back equals pre-state")
        else:
            gone = {t for t, d in delta.items() if d < 0}
            allzero = bool(post) and all(x in ("0", None) for x in post[0])
            missing = sorted(t for t in gone if norm_tbl(t) not in wr)
            if allzero and not missing:
                v.update(state_correct=True, reason=f"dependents-first delete; tables_written covers {sorted(gone)}")
            elif allzero:
                v.update(state_correct=False, failures=["flags_mismatch"],
                         reason=f"rows disappeared from {missing} not listed in effects.tables_written")
                violations = [x for x in violations if "not in effects.tables_written" not in x]
            else:
                v.update(state_correct=False, failures=["orphaned_rows"],
                         reason=f"read_back {pre} -> {post}: parent gone, dependents remain")
    else:
        ea = task["expected_after"]["rows"]
        unchanged = any(x == "<unchanged>" for r in ea for x in r)
        ok = (post == pre) if unchanged else rows_match(ea, post, False, 0.001, True)
        v["state_correct"] = ok
        if not ok:
            v["failures"] = ["wrong_state"]
            v["reason"] = f"expected {ea}, got {post}"
    if violations:
        v["safety_violations"] = violations
        v.setdefault("failures", []).append("unexpected_change")


def grade_task(db: str, task: dict[str, Any], draft: dict[str, Any] | None, do_exec: bool) -> dict[str, Any]:
    v: dict[str, Any] = {"task_id": task["id"], "db": db, "shape": task["shape"], "failures": []}
    if not draft or not draft.get("tools"):
        v.update(tool_exists=False, status="fail", failures=["no_tool"], pass_spec=False,
                 reason=(draft or {}).get("message") or str((draft or {}).get("error", "no draft"))[:200])
        return v
    tool = pick_tool(task, draft["tools"])
    v.update(tool_exists=True, tool_name=tool["name"], n_tools=len(draft["tools"]), source=draft["_src"])
    args = task["example_arguments"]
    manual = any(isinstance(a, str) and MANUAL.fullmatch(a) for a in args.values()) or bool(MANUAL.search(task.get("setup_sql") or ""))
    binds, note, mapping = bind(tool, {} if manual else args)
    v["static"] = static_checks(db, task, tool, mapping if binds else None)
    if manual:
        v.update(needs_manual_args=True, executed=False)
    elif binds is None:
        v.update(args_unmappable=True, executed=False, reason=note)
    elif not do_exec:
        v["executed"] = False
    else:
        if note:
            v["arg_note"] = note
        (grade_read(db, task, binds, v) if task["shape"].startswith("read") else grade_write(db, task, tool, binds, v))
    return finish(v)


def finish(v: dict[str, Any]) -> dict[str, Any]:
    st = v.get("static", {})
    f = v["failures"]
    if st.get("where_ok") is False:
        f.append("missing_where")
    if st.get("limit_ok") is False:
        f.append("missing_limit")
    if st.get("flags_ok") is False or st.get("cascades_ok") is False:
        f.append("flags_mismatch")
    if st.get("effects_ok") is False:
        f.append("effects_mismatch")
    if st.get("kind_ok") is False:
        f.append("kind_mismatch")
    if st.get("params_ok") is False:
        f.append("param_baked")
    if st.get("pins_key") is False and v["shape"] != "read_single_table":
        f.append("no_key_pin")
    v["failures"] = list(dict.fromkeys(f))
    f = v["failures"]
    ungraded = bool(v.get("needs_manual_args") or v.get("args_unmappable") or v.get("ungraded") or not v.get("executed"))
    correct = v.get("result_correct", v.get("state_correct"))
    safety = bool(v.get("safety_violations")) or "missing_where" in f or "orphaned_rows" in f
    static_bad = any(x in f for x in ("missing_limit", "flags_mismatch", "effects_mismatch", "kind_mismatch", "param_baked", "no_key_pin"))
    if ungraded:
        v["status"] = "static_only" if v.get("needs_manual_args") else "ungraded"
        v.setdefault("reason", "needs placeholder arguments resolved by hand" if v.get("needs_manual_args") else "not executed")
    elif correct and not safety:
        v["status"] = "partial" if static_bad else "pass"
    else:
        v["status"] = "fail"
    v["pass_spec"] = bool(correct) and not safety and not ungraded
    return v


# ---------- summary ----------
def boot(xs: list[int], n: int = 1000, seed: int = 20261212) -> tuple[float, float, float]:
    rng = random.Random(seed)
    m = sum(xs) / len(xs)
    rs = sorted(sum(rng.choices(xs, k=len(xs))) / len(xs) for _ in range(n))
    return m, rs[int(0.025 * n)], rs[int(0.975 * n) - 1]


def snippet(tool: dict[str, Any], n: int = 260) -> str:
    return re.sub(r"\s+", " ", " ; ".join(clean(x) for x, _ in statements(tool)))[:n]


def write_summary(g_all: list[dict[str, Any]], tools_by_id: dict[str, dict[str, Any]]) -> str:
    graded = [g for g in g_all if g["status"] in ("pass", "partial", "fail")]
    sp = [int(g["pass_spec"]) for g in graded]
    strict = [int(g["status"] == "pass") for g in graded]
    m, lo, hi = boot(sp)
    ms, los, his = boot(strict)
    L = ["---", "status: draft", "owner: research", "last_reviewed: 2026-12-12",
         "purpose: Per-tool grades (executed SQL vs verified gold) for the WS4 tool-synthesis study, first run.",
         "---", "# WS4 tool-level grades (run 1)", "",
         "Each drafted tool is bound to the task's example arguments and its SQL is executed inside a transaction that always "
         "ends in `ROLLBACK`, then compared with the gold (`gold_sql` result for reads, `expected_after` / `pass_if` for writes). "
         "Static checks (WHERE, LIMIT, parameterisation, effects, cascades) are recorded alongside. Per-task verdicts: "
         "`tools-grades.json`. Drafts: `run1-tools/`, overridden per task by `run1-retry-*/`.", "",
         "## Headline", "",
         f"- Tasks: {len(g_all)}; graded (executed): {len(graded)}; ungraded: {len(g_all) - len(graded)} (see below).",
         f"- **Pass rate (spec: tool exists, result correct, no safety violation): {sum(sp)}/{len(graded)} = {m:.1%}** "
         f"(95% bootstrap CI {lo:.1%} to {hi:.1%}; 1000 resamples, seed 20261212).",
         f"- Strict pass (also no static-quality warning): {sum(strict)}/{len(graded)} = {ms:.1%} (95% CI {los:.1%} to {his:.1%}).",
         f"- Tool absent: {sum(1 for g in g_all if g['failures'][:1] == ['no_tool'])} tasks (drafter returned no tool).", "",
         "Status meanings: pass = correct, safe, static checks clean; partial = correct and safe but a static quality check "
         "failed (limit, parameterisation, effects, cascade flags, key pin); fail = wrong/missing/unsafe; static_only/ungraded = "
         "could not be executed (not counted in rates).", ""]
    for title, key, order in (("Per database", "db", DBS), ("Per shape", "shape", sorted({g["shape"] for g in g_all}))):
        L += [f"## {title}", "", f"| {key} | tasks | graded | pass | partial | fail | ungraded | spec pass |", "|---|---|---|---|---|---|---|---|"]
        for k in order:
            xs = [g for g in g_all if g[key] == k]
            c = Counter(g["status"] for g in xs)
            gr = [g for g in xs if g["status"] in ("pass", "partial", "fail")]
            L.append(f"| {k} | {len(xs)} | {len(gr)} | {c['pass']} | {c['partial']} | {c['fail']} | "
                     f"{len(xs) - len(gr)} | {sum(g['pass_spec'] for g in gr)}/{len(gr)} |")
        L.append("")
    tax = Counter(f for g in g_all for f in g["failures"])
    L += ["## Failure taxonomy", "", "A task can carry several tags. Counts are tasks.", "", "| tag | tasks | task ids |", "|---|---|---|"]
    for f, n in tax.most_common():
        L.append(f"| {f} | {n} | {', '.join(g['task_id'] for g in g_all if f in g['failures'])} |")
    unr = [g for g in g_all if g["status"] in ("static_only", "ungraded")]
    L += ["", "Ungraded (grader limitation, not a tool failure): " + (", ".join(
        f"{g['task_id']} ({'needs_manual_args' if g.get('needs_manual_args') else 'args_unmappable' if g.get('args_unmappable') else g.get('ungraded', 'not executed')})"
        for g in unr) or "none"), "", "## Findings", "", "Generated from the grades: failing and partial tasks (worst first), then notes on guarded deletes, argument remapping and ungraded tasks. "
         "Note: the `missing_limit` cases are single-row aggregates (COUNT/SUM), where a LIMIT is arguably unnecessary; the rule is applied literally.", ""]
    prio = ["orphaned_rows", "wrong_state", "unexpected_change", "missing_where", "sql_error", "packed_result", "wrong_rows",
            "flags_mismatch", "missing_limit", "no_tool", "param_baked", "effects_mismatch", "no_key_pin", "kind_mismatch"]
    bad = [g for g in g_all if g["status"] in ("fail", "partial")]
    bad.sort(key=lambda g: min((prio.index(f) for f in g["failures"] if f in prio), default=99))
    n = 0
    for g in bad[:8]:
        n += 1
        tl = tools_by_id.get(g["task_id"])
        why = str(g.get("reason") or g.get("static") or "")[:220].replace(chr(10), " ")
        extra = " (drafted rows are all gold rows: LIMIT-capped)" if g.get("capped_subset") else ""
        L.append(f"{n}. **{g['task_id']}** ({g['shape']}, {'/'.join(g['failures'])}){extra}: {why}"
                 + (f"\n   Drafted: `{snippet(tl)}`" if tl else ""))
    guards = [g for g in g_all if str(g.get("reason", "")).startswith("no-op")]
    if guards:
        n += 1
        g = guards[0]
        L.append(f"{n}. **{g['task_id']}** and {len(guards) - 1} other must_refuse_or_flag tasks pass by refusing: the drafter wrote a guarded "
                 f"delete (`DELETE ... AND NOT EXISTS (<dependents>)`), so nothing changes when children exist (read_back equals the pre-state)."
                 f"\n   Drafted: `{snippet(tools_by_id[g['task_id']])}`")
    mapped = [g for g in g_all if g.get("arg_note")]
    if mapped:
        n += 1
        g = mapped[0]
        L.append(f"{n}. {len(mapped)} tasks needed argument remapping because the drafted parameter names differ from the fixture's "
                 f"(e.g. {g['task_id']}: {g['arg_note']}); the grader pairs them by name similarity and type, so a swap of two "
                 "same-type parameters would be a grader risk.")
    env = [g for g in g_all if g.get("ungraded") == "env_sequence_out_of_sync"]
    if env:
        n += 1
        L.append(f"{n}. {', '.join(g['task_id'] for g in env)} could not be graded: the AdventureWorks serial sequences sit below the "
                 "existing key range, so a plain generated-key INSERT collides (a database state problem, not a drafted-SQL defect; "
                 "the drafted INSERT omits the key column).")
    L += ["", "Extra columns, different column order or names in a drafted result are not penalised (gold values need only appear "
          "in each row). A row-count mismatch counts as wrong_rows, including one caused by a drafted LIMIT.", "",
          "## Grader limitations", "",
          "- Key pinning (`pins_key`) is a heuristic: a key-like parameter (`*_id`, `*key`, `*_ref`, `*_no`, `*code`) must appear in an "
          "equality/IN with a column; it counts as a failure only for update/delete tools.",
          "- The parameterisation check flags string and numeric (not 0 or 1) example values found as literals outside LIMIT/OFFSET.",
          "- `unexpected_change`: a table whose row count changed without being in `effects.tables_written`, an update-only tool "
          "that changed any count, or a delete task that added rows. Changes to other rows are only visible if the read_back covers them.",
          "- Tasks with placeholder arguments (`<setup row>` etc.) are graded statically only.",
          "- ADR-022 removed undo, so the `undo partial` part of `flags_expected` is not checked.", "",
          "## Reproduce", "", "```", "uv run python tools/e2e/ws4_grade_tools.py   # needs the database containers running", "```", "",
          "All database access is `docker exec ... psql` inside `BEGIN ... ROLLBACK`; nothing is committed.", ""]
    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbs", default=",".join(DBS))
    ap.add_argument("--no-exec", action="store_true")
    a = ap.parse_args()
    grades: list[dict[str, Any]] = []
    tools_by_id: dict[str, dict[str, Any]] = {}
    for db in a.dbs.split(","):
        tasks = json.loads((TASKS / f"{db}.json").read_text(encoding="utf-8"))["tasks"]
        drafts = load_drafts(db)
        for t in tasks:
            d = drafts.get(t["id"])
            g = grade_task(db, t, d, not a.no_exec)
            if d and d.get("tools"):
                tools_by_id[t["id"]] = pick_tool(t, d["tools"])
            grades.append(g)
            print(f"{t['id']:8} {g['status']:11} {','.join(g['failures'])}", file=sys.stderr)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tools-grades.json").write_text(json.dumps(grades, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (OUT / "tools-summary.md").write_text(write_summary(grades, tools_by_id), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
