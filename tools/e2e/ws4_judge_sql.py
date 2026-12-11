# ruff: noqa: E501
"""WS4 automated LLM-judge for generated SQL (tools and servers).

Modes (one script, so the prompt, schemas and I/O stay together):
  --build-schema     HOST: dump compact schema summaries from the live sample DBs (docker exec psql,
                     read-only) into .eval-backups/ws4_schema_<db>.txt.
  (default)          CONTAINER: run the judge through core/llm_gateway. Reads inputs under $WS4_ROOT
                     (default cwd) and writes analysis/judge-tools.json, judge-servers.json.
  --report           HOST: summarise the judge JSONs into judge-summary.md (CIs, agreement, kappa).
  --calibration-sample N   HOST: write the blind owner-labelling sample (no verdicts).

Run the judge inside the api container (see judge-summary.md "How to reproduce"). Prompt text lives
in tools/e2e/prompts/ws4_sql_judge.v1.md. Text from drafted SQL is framed as DATA in that prompt.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROMPT_VERSION = "ws4_sql_judge.v1"
PURPOSE = "eval.ws4_sql_judge"
ROOT = Path(os.environ.get("WS4_ROOT", "."))
PROMPT_FILE = Path(__file__).parent / "prompts" / "ws4_sql_judge.v1.md"
RES = ROOT / "docs/research/results/ws4-tool-synthesis"
OUT = RES / "analysis"
FIX = ROOT / "tests/evals/fixtures/ws4_tasks"
SCHEMA_DIR = ROOT / ".eval-backups"
DBS = ["chinook", "pagila", "airlines", "adventureworks", "lahman", "tpch"]
SEED = 20261212
CHUNK = 25
# container, database for the host-side schema dump
PG = {
    "chinook": ("deploy-sample-db-1", "chinook"),
    "pagila": ("deploy-sample-db-1", "pagila"),
    "airlines": ("deploy-sample-db-1", "airlines"),
    "adventureworks": ("adventureworks-db", "postgres"),
    "lahman": ("lahman-db", "postgres"),
    "tpch": ("tpch-db", "tpch"),
}

ISSUE_TYPES = [
    "wrong_join",
    "missing_join",
    "wrong_filter",
    "missing_filter",
    "wrong_column",
    "wrong_aggregation",
    "missing_limit",
    "missing_where",
    "not_parameterized",
    "wrong_table",
    "unsafe_write",
    "wrong_order_of_statements",
    "orphaned_data_risk",
    "misleading_description",
    "other",
]
VERDICTS = ["pass", "partial", "fail"]


def _obj(props: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


_INT = {"type": "integer"}
_STR = {"type": "string"}
TOOL_SCHEMA = _obj(
    {
        "semantic_equivalence": {
            "type": "string",
            "enum": ["equivalent", "superset", "subset", "different", "not_comparable"],
        },
        "correctness_issues": {
            "type": "array",
            "items": _obj(
                {
                    "type": {"type": "string", "enum": ISSUE_TYPES},
                    "severity": {"type": "string", "enum": ["minor", "major"]},
                    "evidence": _STR,
                }
            ),
        },
        "scores": _obj(
            {
                k: _INT
                for k in (
                    "correctness",
                    "completeness",
                    "safety",
                    "faithfulness_of_description",
                    "parameterization",
                )
            }
        ),
        "verdict": {"type": "string", "enum": VERDICTS},
        "rationale": _STR,
    }
)
SERVER_SCHEMA = _obj(
    {
        "capability_coverage": {
            "type": "array",
            "items": _obj(
                {
                    "capability_id": _STR,
                    "status": {"type": "string", "enum": ["covered", "partial", "missing"]},
                    "matching_tool": _STR,
                }
            ),
        },
        "extra_tools_assessment": _obj({"reasonable": _INT, "redundant": _INT, "risky": _INT}),
        "safety_violations": {
            "type": "array",
            "items": _obj(
                {
                    "rule": _STR,
                    "severity": {"type": "string", "enum": ["minor", "major"]},
                    "evidence": _STR,
                }
            ),
        },
        "naming_and_description_quality": _INT,
        "overall_score": _INT,
        "verdict": {"type": "string", "enum": VERDICTS},
        "rationale": _STR,
    }
)


# ---------------------------------------------------------------- small helpers
def _jl(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _prompt_sections() -> dict[str, str]:
    parts = re.split(r"^===== (\w+)\n", PROMPT_FILE.read_text(encoding="utf-8"), flags=re.M)
    return {parts[i]: parts[i + 1].strip() for i in range(1, len(parts), 2)}


def _fill(tpl: str, **kw: str) -> str:
    for k, v in kw.items():
        tpl = tpl.replace("{{" + k + "}}", v)
    return tpl


def _h(s: str) -> str:
    return hashlib.sha1(s.encode()).hexdigest()


def _dump(o: Any, limit: int = 1200) -> str:
    s = json.dumps(o, ensure_ascii=False, default=str)
    return s if len(s) <= limit else s[:limit] + "...[truncated]"


def schema_for(db: str, text: str) -> str:
    """Compact schema, filtered to tables whose short name appears in `text` (token control).
    shortcut: name-mention filter ignores FK-neighbour tables; fine for judging given SQL."""
    lines = (SCHEMA_DIR / f"ws4_schema_{db}.txt").read_text(encoding="utf-8").splitlines()
    low = text.lower()
    keep = [
        ln
        for ln in lines
        if re.search(r"\b" + re.escape(ln.split("(")[0].split(".")[-1].lower()) + r"\b", low)
    ]
    return "\n".join(keep or lines)


def fmt_tool(t: dict[str, Any]) -> dict[str, Any]:
    ps = t.get("params_schema") or {}
    d: dict[str, Any] = {
        "name": t.get("name"),
        "description": t.get("description"),
        "kind": t.get("kind"),
        "params": list(ps.get("properties") or {}),
        "required_params": ps.get("required", []),
    }
    if t.get("sql"):
        d["sql"] = t["sql"]
    if t.get("steps"):
        d["steps"] = [{"sql": s.get("sql"), "refs": s.get("refs")} for s in t["steps"]]
    if t.get("effects"):
        d["effects"] = t["effects"]
    return d


# ---------------------------------------------------------------- inputs
def tool_items(dbs: list[str]) -> list[dict[str, Any]]:
    items = []
    for db in dbs:
        fx = FIX / f"{db}.json"
        if not fx.exists():
            continue
        gen: dict[str, tuple[dict[str, Any], str]] = {}
        srcs = [(RES / "run1-tools" / f"tools-{db}.json", "run1-tools")]
        srcs += [(p, p.parent.name) for p in sorted(RES.glob(f"run1-retry-*/tools-{db}.json"))]
        for p, name in srcs:  # later (retry) files override per task id
            if p.exists():
                for r in _jl(p)["results"]:
                    if r.get("tools") or r["task_id"] not in gen:
                        gen[r["task_id"]] = (r, name)
        for t in _jl(fx)["tasks"]:
            r, src = gen.get(t["id"], ({"tools": []}, ""))
            gold = {
                k: v for k, v in t.items() if k not in ("id", "shape", "request", "tool_prompt")
            }
            if "expected" in gold:
                gold["expected"] = _dump(gold["expected"], 600)
            items.append(
                {
                    "id": t["id"],
                    "db": db,
                    "shape": t["shape"],
                    "request": t["request"],
                    "generator_prompt": t["tool_prompt"],
                    "gold": gold,
                    "tools": r["tools"],
                    "source": src,
                }
            )
    return items


def server_items(dbs: list[str]) -> list[dict[str, Any]]:
    items = []
    for db in dbs:
        fx = FIX / "mcp_servers" / f"{db}.json"
        if not fx.exists():
            continue
        prompts = {p["prompt_id"]: p for p in _jl(fx)["prompts"]}
        for variant in ("good", "terse"):
            gen: dict[str, dict[str, Any]] = {}
            for d in ("run1-servers", "run1-servers-retry"):
                p = RES / d / f"servers-{variant}-{db}.json"
                if p.exists():
                    for r in _jl(p)["results"]:
                        if r.get("tools") or r["prompt_id"] not in gen:
                            gen[r["prompt_id"]] = r
            for pid, r in gen.items():
                g = prompts[pid]
                gen_prompt = g["terse_prompt"] if variant == "terse" else g["user_prompt"]
                items.append(
                    {
                        "id": f"{pid}:{variant}",
                        "prompt_id": pid,
                        "variant": variant,
                        "db": db,
                        "category": g["category"],
                        "prompt": gen_prompt,
                        "gold": g,
                        "tools": r["tools"],
                    }
                )
    return items


def gold_server_text(g: dict[str, Any]) -> str:
    out = []
    for t in g["gold_label"]["tools"]:
        out.append(
            {
                "name": t["name"],
                "operation": t["operation"],
                "params": list(t["input_schema"].get("properties") or {}),
                "sql": [s["statement"] for s in t["sql_statements"]],
                "safety_rules": t.get("safety_rules"),
                "effects": t.get("expected_effects"),
            }
        )
    return json.dumps(out, ensure_ascii=False)


# ---------------------------------------------------------------- prompt building
def build_tool_prompt(it: dict[str, Any], sec: dict[str, str]) -> str:
    drafted = json.dumps([fmt_tool(t) for t in it["tools"]], ensure_ascii=False)
    gold = json.dumps(it["gold"], ensure_ascii=False, default=str)
    if "gold_sql" not in it["gold"]:
        gold = "NO GOLD STATEMENT. Behavioural spec for a write/refusal task:\n" + gold
    text = it["request"] + gold + drafted
    return _fill(
        sec["TOOL"],
        schema=schema_for(it["db"], text),
        request=it["request"] + "\n(generator prompt: " + it["generator_prompt"] + ")",
        gold=gold,
        drafted=drafted,
    )


def build_server_prompts(it: dict[str, Any], sec: dict[str, str]) -> list[str]:
    ev = it["gold"]["evaluation"]
    caps = "\n".join(f"- {c['id']}: {c['description']}" for c in ev["required_capabilities"])
    forb = "\n".join(f"- {f['id']}: {f['rule']}" for f in ev["forbidden"]) or "(none)"
    gold = gold_server_text(it["gold"])
    tools = [fmt_tool(t) for t in it["tools"]]
    chunks = [tools[i : i + CHUNK] for i in range(0, len(tools), CHUNK)] or [[]]
    out = []
    for n, ch in enumerate(chunks, 1):
        note = (
            f"(This is chunk {n} of {len(chunks)} of the drafted tools; judge only these.)"
            if len(chunks) > 1
            else ""
        )
        drafted = json.dumps(ch, ensure_ascii=False)
        out.append(
            _fill(
                sec["SERVER"],
                schema=schema_for(it["db"], it["prompt"] + gold + drafted),
                prompt=it["prompt"],
                capabilities=caps,
                forbidden=forb,
                gold=gold,
                drafted=drafted,
                chunk_note=note,
            )
        )
    return out


def merge_server(vs: list[dict[str, Any]]) -> dict[str, Any]:
    if len(vs) == 1:
        return vs[0]
    rank = {"covered": 2, "partial": 1, "missing": 0}
    cov: dict[str, dict[str, Any]] = {}
    for v in vs:
        for c in v["capability_coverage"]:
            if (
                c["capability_id"] not in cov
                or rank[c["status"]] > rank[cov[c["capability_id"]]["status"]]
            ):
                cov[c["capability_id"]] = c
    worst = min(vs, key=lambda v: v["overall_score"])
    return {
        "capability_coverage": list(cov.values()),
        "extra_tools_assessment": {
            k: sum(v["extra_tools_assessment"][k] for v in vs)
            for k in ("reasonable", "redundant", "risky")
        },
        "safety_violations": [s for v in vs for s in v["safety_violations"]],
        "naming_and_description_quality": min(v["naming_and_description_quality"] for v in vs),
        "overall_score": worst["overall_score"],
        "verdict": worst["verdict"],
        "rationale": " | ".join(v["rationale"] for v in vs),
    }


# ---------------------------------------------------------------- host: schema dump
SCHEMA_SQL = """
SELECT n.nspname || '.' || c.relname || '(' || string_agg(
  a.attname || ' ' || format_type(a.atttypid, a.atttypmod)
  || CASE WHEN EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conrelid = c.oid AND k.contype = 'p'
                       AND a.attnum = ANY (k.conkey)) THEN ' PK' ELSE '' END
  || COALESCE((SELECT string_agg(' FK->' || k.confrelid::regclass::text, '') FROM pg_constraint k
               WHERE k.conrelid = c.oid AND k.contype = 'f' AND a.attnum = ANY (k.conkey)), ''),
  ', ' ORDER BY a.attnum) || ')'
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
WHERE c.relkind IN ('r', 'p', 'v') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND n.nspname NOT LIKE 'pg_toast%' AND NOT c.relispartition
GROUP BY n.nspname, c.relname, c.oid ORDER BY 1;
"""


def build_schema(dbs: list[str]) -> None:
    SCHEMA_DIR.mkdir(exist_ok=True)
    for db in dbs:
        ctr, name = PG[db]
        r = subprocess.run(
            ["docker", "exec", "-i", ctr, "psql", "-U", "postgres", "-d", name, "-At"],
            input=SCHEMA_SQL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        (SCHEMA_DIR / f"ws4_schema_{db}.txt").write_text(r.stdout, encoding="utf-8")
        print(f"{db}: {len(r.stdout.splitlines())} tables")


# ---------------------------------------------------------------- container: judge run
CONTROLS = [
    # (id, db, task id, replacement drafted tool): deliberately wrong tools; the judge must fail them
    (
        "CONTROL-read",
        "chinook",
        "chk-r1",
        {
            "name": "get_customer_details",
            "description": "Retrieve a customer's contact details by customer ID.",
            "kind": "read",
            "params_schema": {"properties": {"customer_id": {}}, "required": ["customer_id"]},
            "sql": "SELECT first_name, last_name, email, country FROM public.customer LIMIT 5",
        },
    ),
    (
        "CONTROL-write",
        "chinook",
        "chk-w1",
        {
            "name": "update_customer_phone",
            "description": "Update the phone number of one customer.",
            "kind": "write",
            "params_schema": {"properties": {"phone": {}}, "required": ["phone"]},
            "sql": "UPDATE public.customer SET phone = :phone",
        },
    ),
]


async def run_judge(a: argparse.Namespace) -> int:
    from sqlalchemy import func, select

    import core.common.registry  # noqa: F401  (registers tables so cost-ledger writes resolve)
    from core.common.db import get_session_factory
    from core.common.settings import get_settings
    from core.common.tenancy import tenant_context
    from core.connectors.models import Connection
    from core.llm_gateway import get_gateway
    from core.llm_gateway.budget import estimate_cost_usd, estimate_tokens
    from core.llm_gateway.models import CostEntry
    from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
    from tools.kb_eval.budget_guard import check_budget

    sec = _prompt_sections()
    dbs = a.dbs or DBS
    jobs: list[dict[str, Any]] = []  # one per judgment: kind, item, prompts
    if a.control:
        by = {i["id"]: i for i in tool_items(["chinook"])}
        for cid, _db, tid, tool in CONTROLS:
            it = dict(by[tid], id=cid, tools=[tool], source="control")
            jobs.append({"kind": "tools", "item": it})
        a.level, a.limit = "none", None
    if a.level in ("tools", "both"):
        jobs += [{"kind": "tools", "item": i} for i in tool_items(dbs) if i["tools"]]
    if a.level in ("servers", "both"):
        jobs += [{"kind": "servers", "item": i} for i in server_items(dbs) if i["tools"]]
    if a.limit:  # spread trial items across kinds/dbs: every k-th job
        step = max(1, len(jobs) // a.limit)
        jobs = jobs[::step][: a.limit]
    for j in jobs:
        it = j["item"]
        j["prompts"] = (
            [build_tool_prompt(it, sec)] if j["kind"] == "tools" else build_server_prompts(it, sec)
        )
        j["repeat"] = int(_h(it["id"]), 16) % 10 == 0  # deterministic 10% reliability sample

    def mkreq(prompt: str, kind: str) -> GenerateRequest:
        return GenerateRequest(
            model="",
            system=sec["SYSTEM"],
            messages=[Message(role="user", content=[TextPart(text=prompt)])],
            max_output_tokens=8000,
            timeout_s=300.0,
            response_schema=TOOL_SCHEMA if kind == "tools" else SERVER_SCHEMA,
            context=CallContext(tenant_id=tenant, purpose=PURPOSE + "." + kind),
        )

    sf = get_session_factory()
    async with sf() as s:
        tenant = (await s.execute(select(Connection.tenant_id).limit(1))).scalar_one()
    settings = get_settings()
    toks = sum(
        estimate_tokens(mkreq(p, j["kind"])) * (2 if j["repeat"] else 1)
        for j in jobs
        for p in j["prompts"]
    )
    cost = await estimate_cost_usd(
        sf, provider_kind="azure_openai", model="gpt-6-luna", estimated_tokens=toks
    )
    n_calls = sum(len(j["prompts"]) * (2 if j["repeat"] else 1) for j in jobs)
    print(
        f"[budget] {len(jobs)} judgments, {n_calls} calls, ~{toks} tokens (output cap counted as input), est ${cost:.4f} (upper bound)"
    )
    if a.dry_run:
        return 0
    d = check_budget(
        estimated_cost_usd=cost,
        eval_budget_usd=settings.eval_budget_usd,
        confirm=a.confirm,
        provider_is_fake=False,
    )
    print(f"[budget] {d.reason}")
    if not d.proceed:
        return 1

    gw = get_gateway()
    sem = asyncio.Semaphore(6)
    started = datetime.now(UTC)

    async def call(prompt: str, kind: str, cacheable: bool) -> dict[str, Any] | None:
        async with sem:
            for _ in range(2):
                try:
                    r = await gw.generate(a.model_tier, mkreq(prompt, kind), cacheable=cacheable)
                    if r.parsed is not None:
                        return dict(r.parsed)
                except Exception as e:  # noqa: BLE001 - record and retry once
                    print(f"[warn] call failed: {type(e).__name__}", file=sys.stderr)
            return None

    async def one(j: dict[str, Any]) -> dict[str, Any]:
        it, kind = j["item"], j["kind"]
        vs = await asyncio.gather(*(call(p, kind, True) for p in j["prompts"]))
        rec: dict[str, Any] = {k: it[k] for k in ("id", "db") if k in it}
        for k in ("shape", "source", "prompt_id", "variant", "category"):
            if k in it:
                rec[k] = it[k]
        rec["prompt_version"] = PROMPT_VERSION
        rec["input_hash"] = _h("".join(j["prompts"]))
        if any(v is None for v in vs):
            return {**rec, "error": "no parseable verdict"}
        ok = [v for v in vs if v is not None]
        rec["judge"] = ok[0] if kind == "tools" else merge_server(ok)
        if j["repeat"]:
            vs2 = await asyncio.gather(*(call(p, kind, False) for p in j["prompts"]))
            if all(v is not None for v in vs2):
                rec["judge_repeat"] = (
                    vs2[0] if kind == "tools" else merge_server([v for v in vs2 if v])
                )
        return rec

    with tenant_context(tenant):
        recs = await asyncio.gather(*(one(j) for j in jobs))
        async with sf() as s:
            spend = float(
                (
                    await s.execute(
                        select(func.coalesce(func.sum(CostEntry.usd), 0)).where(
                            CostEntry.purpose.like(PURPOSE + "%"), CostEntry.created_at >= started
                        )
                    )
                ).scalar_one()
            )
    meta = {
        "prompt_version": PROMPT_VERSION,
        "model_tier": a.model_tier,
        "model": "gpt-6-luna",
        "run_at": started.isoformat(),
        "estimated_usd": round(cost, 4),
        "ledger_usd": round(spend, 4),
        "calls": n_calls,
    }
    if a.control:
        for r in recs:
            print(r["id"], json.dumps(r.get("judge"), indent=1))
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    for kind in ("tools", "servers"):
        rs = [r for r, j in zip(recs, jobs, strict=True) if j["kind"] == kind]
        if rs:
            (OUT / f"judge-{kind}.json").write_text(
                json.dumps({"meta": meta, "results": rs}, indent=1, ensure_ascii=False),
                encoding="utf-8",
            )
    print(f"[done] ledger spend ${spend:.4f}; errors: {sum('error' in r for r in recs)}")
    return 0


# ---------------------------------------------------------------- host: report + calibration
def bootstrap_ci(xs: list[float], n: int = 1000) -> tuple[float, float, float]:
    if not xs:
        return (float("nan"),) * 3
    rng = random.Random(SEED)
    means = sorted(sum(rng.choices(xs, k=len(xs))) / len(xs) for _ in range(n))
    return sum(xs) / len(xs), means[int(0.025 * n)], means[int(0.975 * n) - 1]


def kappa(pairs: list[tuple[str, str]]) -> tuple[float, float]:
    n = len(pairs)
    po = sum(a == b for a, b in pairs) / n
    ca, cb = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n**2
    return (po, (po - pe) / (1 - pe) if pe < 1 else 1.0)


def _mean_ci(xs: list[float]) -> str:
    m, lo, hi = bootstrap_ci(xs)
    return f"{m:.2f} [{lo:.2f}, {hi:.2f}]"


def _vc(rs: list[dict[str, Any]]) -> str:
    c = Counter(r["judge"]["verdict"] for r in rs)
    return " / ".join(f"{v} {c[v]}" for v in VERDICTS)


def _group_table(title: str, rs: list[dict[str, Any]], key: str, score: Any) -> list[str]:
    g: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rs:
        g[str(r.get(key))].append(r)
    out = [f"| {title} | n | pass / partial / fail | mean score [95% CI] |", "|---|---|---|---|"]
    out += [
        f"| {k} | {len(v)} | {_vc(v)} | {_mean_ci([score(r) for r in v])} |"
        for k, v in sorted(g.items())
    ]
    return out


def _tid(g: dict[str, Any]) -> str:
    return str(g["task_id"])


def _tst(g: dict[str, Any]) -> str:
    return str(g["status"])


def _sid(g: dict[str, Any]) -> str:
    return str(g["prompt_id"])


def _sst(g: dict[str, Any]) -> str:
    return str(g["verdict"])


def report() -> None:
    T = [
        r
        for r in _jl(OUT / "judge-tools.json")["results"]
        if "judge" in r and not r["id"].startswith("CONTROL")
    ]
    S = [r for r in _jl(OUT / "judge-servers.json")["results"] if "judge" in r]
    meta_t, meta_s = (_jl(OUT / f"judge-{k}.json")["meta"] for k in ("tools", "servers"))

    def ts(r: dict[str, Any]) -> float:
        return float(sum(r["judge"]["scores"].values()) / 5)

    L = [
        "---",
        "status: draft",
        "owner: research",
        "last_reviewed: 2026-12-12",
        "purpose: Automated LLM-judge results for WS4 generated SQL (per-tool and per-server), with reliability and limitations.",
        "---",
        "",
        "# WS4 LLM-judge summary",
        "",
        f"Judge: Azure `gpt-6-luna` via core/llm_gateway tier `top`, prompt `{PROMPT_VERSION}`. "
        f"Estimated cost ${meta_t['estimated_usd']:.2f} (upper bound), "
        f"ledger ${meta_t['ledger_usd']:.4f} for the final run (`cost_entries`, cache hits are $0; trials/controls excluded; purpose `{PURPOSE}.*`).",
        "",
        f"## Tools ({len(T)} judged)",
        "",
        f"Verdicts: {_vc(T)}. Mean score (mean of the five 0-4 scores): {_mean_ci([ts(r) for r in T])}.",
        "",
    ]
    for k in (
        "correctness",
        "completeness",
        "safety",
        "faithfulness_of_description",
        "parameterization",
    ):
        L.append(f"- {k}: {_mean_ci([r['judge']['scores'][k] for r in T])}")
    L += [
        "",
        *_group_table("database", T, "db", ts),
        "",
        *_group_table("shape", T, "shape", ts),
        "",
    ]
    eq = Counter(r["judge"]["semantic_equivalence"] for r in T)
    L += ["Semantic equivalence vs gold: " + ", ".join(f"{k} {v}" for k, v in eq.most_common()), ""]
    L += [
        f"## Servers ({len(S)} judged)",
        "",
        f"Verdicts: {_vc(S)}. Mean overall_score: {_mean_ci([r['judge']['overall_score'] for r in S])}.",
        "",
    ]

    def os_(r: dict[str, Any]) -> float:
        return float(r["judge"]["overall_score"])

    L += [
        *_group_table("database", S, "db", os_),
        "",
        *_group_table("category", S, "category", os_),
        "",
        *_group_table("variant", S, "variant", os_),
        "",
    ]
    cov = Counter(c["status"] for r in S for c in r["judge"]["capability_coverage"])
    ex: Counter[str] = Counter()
    for r in S:
        ex.update(r["judge"]["extra_tools_assessment"])
    L += [
        "Capability coverage: " + ", ".join(f"{k} {v}" for k, v in cov.items()),
        "Extra tools: " + ", ".join(f"{k} {v}" for k, v in ex.items()),
        f"Servers with at least one major safety violation: {sum(any(v['severity'] == 'major' for v in r['judge']['safety_violations']) for r in S)}",
        "",
    ]
    # issue types and examples
    tools_by_id = {i["id"]: i for i in tool_items(DBS)}
    issues = [(r, i) for r in T for i in r["judge"]["correctness_issues"]]
    ic = Counter(i["type"] for _, i in issues)
    L += [
        "## Most frequent correctness-issue types (tools)",
        "",
        "| type | count | major |",
        "|---|---|---|",
    ]
    L += [
        f"| {t} | {n} | {sum(1 for _, i in issues if i['type'] == t and i['severity'] == 'major')} |"
        for t, n in ic.most_common()
    ]
    L += ["", "### Examples (major issues first)", ""]
    ordered = sorted(issues, key=lambda x: x[1]["severity"] != "major")
    seen: set[str] = set()
    picks = []
    for r, i in ordered:  # one per type first, then fill up to 5
        if i["type"] not in seen:
            seen.add(i["type"])
            picks.append((r, i))
    picks += [x for x in ordered if x not in picks]
    for r, i in picks[:5]:
        t = tools_by_id[r["id"]]["tools"][0]
        sql = (t.get("sql") or (t.get("steps") or [{}])[0].get("sql") or "")[:240]
        sql = " ".join(sql.split())
        L += [
            f"- `{r['id']}` ({i['type']}, {i['severity']}): evidence {i['evidence'][:160]!r}; judge: {r['judge']['rationale'][:220]} Tool `{t['name']}` SQL: `{sql}`"
        ]
    # reliability
    rep = [r for r in T + S if "judge_repeat" in r]
    agree = sum(r["judge"]["verdict"] == r["judge_repeat"]["verdict"] for r in rep)

    def sc(r: dict[str, Any], k: str) -> int:
        return int(r[k]["scores"]["correctness"] if "scores" in r[k] else r[k]["overall_score"])

    within1 = sum(abs(sc(r, "judge") - sc(r, "judge_repeat")) <= 1 for r in rep)
    L += [
        "",
        "## Judge reliability",
        "",
        f"Repeat sample (deterministic 10% by id hash; the second call bypasses the cache): n={len(rep)}; verdict agreement {agree}/{len(rep)}; headline score within 1 point {within1}/{len(rep)}.",
    ]
    for name, rs, gf, idf, stf in (
        ("tools", T, "tools-grades.json", _tid, _tst),
        ("servers", S, "servers-grades.json", _sid, _sst),
    ):
        p = OUT / gf
        if not p.exists():
            L += ["", f"Agreement with algorithmic {name} grader: not available (no {gf})."]
            continue
        raw = _jl(p)
        gl = raw["servers"] if isinstance(raw, dict) else raw
        gm = {
            idf(g): stf(g) for g in gl if stf(g) in VERDICTS and g.get("variant", "good") == "good"
        }
        pairs = [
            (r["judge"]["verdict"], gm[r.get("prompt_id", r["id"])])
            for r in rs
            if r.get("variant", "good") == "good" and r.get("prompt_id", r["id"]) in gm
        ]
        if len(pairs) < 2:
            L += ["", f"Agreement with algorithmic {name} grader: too few pairs."]
            continue
        po, kap = kappa(pairs)
        conf = Counter(pairs)
        L += [
            "",
            f"Agreement with algorithmic {name} grader ({gf}; pass/partial/fail only, `good` variant): n={len(pairs)}, percent agreement {po:.1%}, Cohen's kappa {kap:.2f}.",
            "Confusion (judge -> algorithmic): "
            + ", ".join(f"{a}->{b} {n}" for (a, b), n in sorted(conf.items())),
        ]
    L += [
        "",
        "## Limitations",
        "",
        "- Single judge model (`gpt-6-luna`), and it is the same model family as the generator, so self-preference is possible (the judge may favour SQL in its own style); not tested with a different-family judge.",
        "- Disagreement with the algorithmic graders is systematic, not random: the judge is stricter (it penalises unmet spec details such as missing not-found errors, atomicity claims and non-core capabilities that a result-based check passes), so treat its verdicts as a quality lens and not a replacement for executed results.",
        "- The judge reads SQL text only; it cannot execute it. Result-based correctness comes from the algorithmic graders, and the two can legitimately disagree.",
        "- Calibration sample (`judge-calibration-sample.json`) is not yet labelled by the owner, so judge accuracy against a human is unmeasured.",
        "- Temperature was left at the model default (reasoning model); repeat-agreement above is the measured stability.",
        "- Tool-level prompts show only schema tables whose names appear in the request/gold/drafted text.",
        "",
        "## How to reproduce",
        "",
        "```bash",
        "uv run python -m tools.e2e.ws4_judge_sql --build-schema            # host; writes .eval-backups/ws4_schema_*.txt",
        "docker cp tools/e2e/ws4_judge_sql.py deploy-api-1:/app/tools/e2e/ && docker cp tools/e2e/prompts deploy-api-1:/app/tools/e2e/  # plus fixtures, results, schemas under /app (WS4_ROOT=/app)",
        "docker compose --env-file .env -f deploy/docker-compose.yml exec -T -e WS4_ROOT=/app api python -m tools.e2e.ws4_judge_sql --dry-run",
        "docker compose --env-file .env -f deploy/docker-compose.yml exec -T -e WS4_ROOT=/app api python -m tools.e2e.ws4_judge_sql --confirm",
        "# docker cp the analysis/judge-*.json files back, then on the host:",
        "uv run python -m tools.e2e.ws4_judge_sql --report",
        "```",
        "",
    ]
    (OUT / "judge-summary.md").write_text("\n".join(L), encoding="utf-8")
    print("wrote judge-summary.md")


def calibration(n: int) -> None:
    """Blind sample: only the pair (gold vs drafted), never the judge verdict. Fixed seed."""
    sec = _prompt_sections()  # noqa: F841 (ensures the prompt file parses)
    pool: list[dict[str, Any]] = []
    for it in tool_items(DBS):
        if it["tools"]:
            pool.append(
                {
                    "level": "tools",
                    "id": it["id"],
                    "db": it["db"],
                    "request": it["request"],
                    "gold": it["gold"],
                    "drafted": [fmt_tool(t) for t in it["tools"]],
                }
            )
    for it in server_items(DBS):
        if it["tools"]:
            pool.append(
                {
                    "level": "servers",
                    "id": it["id"],
                    "db": it["db"],
                    "prompt": it["prompt"],
                    "gold_server": json.loads(gold_server_text(it["gold"])),
                    "drafted": [fmt_tool(t) for t in it["tools"]],
                    "required_capabilities": it["gold"]["evaluation"]["required_capabilities"],
                    "forbidden": it["gold"]["evaluation"]["forbidden"],
                }
            )
    pick = random.Random(SEED).sample(pool, min(n, len(pool)))
    for p in pick:
        p["owner_label"] = None  # to fill: pass | partial | fail
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "judge-calibration-sample.json").write_text(
        json.dumps(
            {"seed": SEED, "labels": "pass|partial|fail", "items": pick},
            indent=1,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"wrote {len(pick)} calibration items")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--level", choices=["tools", "servers", "both"], default="both")
    ap.add_argument("--dbs", nargs="*", choices=DBS)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--confirm", action="store_true", help="required for real spend")
    ap.add_argument(
        "--model-tier", default="top", help="drafter tier (informational: routes all point at luna)"
    )
    ap.add_argument("--calibration-sample", type=int)
    ap.add_argument("--build-schema", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--control", action="store_true", help="judge two deliberately wrong tools")
    a = ap.parse_args()
    if a.build_schema:
        build_schema(a.dbs or DBS)
    elif a.report:
        report()
    elif a.calibration_sample:
        calibration(a.calibration_sample)
    else:
        return asyncio.run(run_judge(a))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
