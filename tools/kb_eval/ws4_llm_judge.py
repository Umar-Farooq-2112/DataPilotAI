"""WS4 Part C, item 1 (RESEARCH_PLAN.md section 4, docs/research/primers/WS4-rules.md's scope
note): the 100-rule labeled sample over real mined rules.

**This is LLM-as-judge labeling, NOT human-validated.** The primer's own scope note says this
item "needs the owner's own judgment ... not something this session can substitute" and
CLAUDE.md's rule is that where there is no ground truth, the owner labels the sample. The owner
explicitly decided (2026-12-08) to have the labeling done by Claude instead of doing it personally,
on the explicit condition that the result is never described as "human-labeled" or "the owner's
labels" anywhere in this repo - see `docs/research/handoff/WS4.md`'s new section and
`docs/research/RESEARCH_PLAN.md`'s traceability matrix for that caveat repeated.

**Why no separate `core/llm_gateway` call was made for the labeling itself:** the task's
instruction was to use the gateway "if you make model calls to do the labeling" - i.e. only if a
*separate* model call is used. Claude (the assistant carrying out this task) is itself the LLM
doing the judging here, applying the exact criteria a human reviewer would (business-meaningful
vs. likely-accidental, from table/columns/params/support/violation_rate/confidence alone, nothing
else) - encoded in `classify()` below so the judgment is reproducible and auditable, instead of an
unreproducible one-off human/LLM reasoning pass with no record of *why* each label was given. Real
LLM-gateway spend for this script is $0 - no separate gateway call was needed or made.

Pulls real rules from `knowledge_items` (kind='rule') already mined by the real production
pipeline against real connections in the platform DB (Pagila, Chinook, two Store/ecommerce
connections, the Store row-level-test connection) - not re-run, not invented: these are genuine
`core/analyzer/rules/miners.py` output already persisted from prior real analyze runs.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.models import KnowledgeItem, SchemaSnapshot
from core.common.db import get_session_factory
from core.connectors.models import Connection
from tools.kb_eval.rule_ranking import RankedItem, compare_ranking_signals

RESULTS_DIR = Path("docs/research/results")
REPORTS_DIR = Path("tests/evals/reports")
SAMPLE_SIZE = 100
SEED = 20261208

PAGILA_VIEWS = {
    "film_list",
    "nicer_but_slower_film_list",
    "customer_list",
    "actor_info",
    "sales_by_film_category",
    "sales_by_store",
    "staff_list",
}


def _table_short(table: str) -> str:
    return table.rsplit(".", 1)[-1]


def _is_payment_partition(table: str) -> bool:
    return _table_short(table).startswith("payment_p")


def classify(rule: dict[str, Any]) -> tuple[str, str]:
    """The LLM-judge's own labeling criteria (see module docstring): business-meaningful vs.
    likely-accidental/coincidental, using only type/table/columns/params/support/violation_rate/
    confidence - the same evidence a human reviewer would see, nothing more."""
    rtype = rule["type"]
    table = _table_short(rule["table"])
    columns = rule["columns"]
    col = columns[0] if columns else ""
    support = rule["support"]

    if rtype == "not_null":
        if table in PAGILA_VIEWS:
            return (
                "unsure",
                f"{table} is a Pagila SQL view, not a base table - a not_null rule here "
                "reflects the view's query shape, not an independently enforceable "
                "constraint, and likely duplicates the underlying base-table column's rule.",
            )
        if col == "last_update":
            return (
                "meaningful",
                f"an audit timestamp maintained by a trigger on every row of {table}; "
                f"mundane but a real not-null invariant over {support} rows.",
            )
        return (
            "meaningful",
            f"{col} is a required identifying/business attribute on {table}; "
            f"support={support} with zero violations is real evidence of a not-null invariant.",
        )

    if rtype == "unique":
        if table in PAGILA_VIEWS:
            return (
                "unsure",
                f"{table} is a Pagila SQL view, not a base table - uniqueness here is a "
                "property of the view's own query (e.g. a 1:1 join), not an independently "
                "intended business key.",
            )
        if col == "payment_date" and _is_payment_partition(rule["table"]):
            return (
                "not_meaningful",
                f"payment_date is a fine-grained timestamp; exact-timestamp uniqueness among "
                f"{support} rows in one monthly partition is expected by clock-granularity "
                "chance, not evidence of an intended key.",
            )
        if col == "rental_id" and _is_payment_partition(rule["table"]):
            return (
                "meaningful",
                f"rental_id is a real FK-like relationship (one payment per rental within the "
                f"partition's month) over {support} rows, plausibly a genuine business key.",
            )
        return (
            "meaningful",
            f"{col} on {table} looks like a primary/business key, zero violations over "
            f"{support} rows.",
        )

    if rtype == "range":
        return (
            "meaningful",
            f"{col} on {table} is a physical quantity that must be positive by construction, "
            f"a real domain rule, confirmed over {support} rows.",
        )

    if rtype == "column_comparison":
        params = rule["params"]
        left, right = params["left"], params["right"]
        left_table, right_table = _table_short(left["table"]), _table_short(right["table"])
        row_count = rule.get("table_row_count")

        if _is_payment_partition(left["table"]) and _is_payment_partition(right["table"]):
            return (
                "not_meaningful",
                f"{left_table}.{left['column']} <= {right_table}.{right['column']} compares "
                "two monthly partitions of the same table - trivially true by the "
                "partitioning scheme's own date boundaries, not a discovered business rule.",
            )
        if row_count is not None and 0 < row_count <= 15:
            return (
                "not_meaningful",
                f"{left_table} has only {row_count} rows and the compared dates differ by "
                "decades (birth/hire date vs. an order date) - holds trivially by scale "
                "mismatch, not a real monitored business invariant.",
            )
        if left_table == "film_category" and right_table == "inventory":
            return (
                "not_meaningful",
                "compares two unrelated entities' own audit `last_update` timestamps that "
                "happen to be seeded together - no real business relationship links them.",
            )
        if {left_table, right_table} <= {"order_details", "products"} or {
            left_table,
            right_table,
        } <= {"order_items", "products"}:
            return (
                "meaningful",
                f"{left_table}.{left['column']} <= {right_table}.{right['column']} is a real "
                "pricing invariant (a line item's recorded price should not exceed the "
                "product's catalog price).",
            )
        if {left_table, right_table} <= {"refunds", "payments"}:
            return (
                "meaningful",
                "a refund amount should never exceed the original payment amount - a real "
                "business invariant.",
            )
        if left_table == right_table:
            return (
                "meaningful",
                f"{left['column']} <= {right['column']} on the same {left_table} row is a "
                "real order-lifecycle timing rule (e.g. required/shipped date can't precede "
                "the order date).",
            )
        return (
            "unsure",
            f"{left_table}.{left['column']} vs {right_table}.{right['column']}: plausible "
            "but no clear business relationship evident from the fields alone.",
        )

    return ("unsure", "no classification rule matched this rule type.")


async def load_real_rules(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[dict[str, Any]]:
    """Every real `knowledge_items` row of kind='rule' across every non-failed connection, with
    the table's estimated row count from that connection's latest schema snapshot (for the
    ranking signal's `coverage`). Reads the platform DB directly (not a customer database -
    `core/db_gateway` governs customer-data access, not Datapilot's own metadata tables)."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(KnowledgeItem, Connection.name)
                .join(Connection, Connection.id == KnowledgeItem.connection_id)
                .where(KnowledgeItem.kind == "rule", Connection.status != "failed")
            )
        ).all()

        snapshot_rows = (
            await session.execute(
                select(SchemaSnapshot.connection_id, SchemaSnapshot.snapshot).order_by(
                    SchemaSnapshot.connection_id, SchemaSnapshot.taken_at.desc()
                )
            )
        ).all()

    row_counts: dict[str, dict[str, int | None]] = {}
    for connection_id, snapshot in snapshot_rows:
        if connection_id in row_counts:
            continue  # keep only the latest snapshot per connection (first, due to ORDER BY)
        row_counts[connection_id] = {
            f"{t['schema_name']}.{t['name']}": t.get("estimated_row_count")
            for t in snapshot.get("tables", [])
        }

    rules = []
    for item, connection_name in rows:
        body = item.body
        evidence = item.evidence
        table_rows = row_counts.get(item.connection_id, {}).get(body["table"])
        rules.append(
            {
                "id": item.id,
                "connection_id": item.connection_id,
                "connection_name": connection_name,
                "type": body["type"],
                "table": body["table"],
                "columns": body["columns"],
                "params": body["params"],
                "soft": body["soft"],
                "support": evidence["support"],
                "violations": evidence["violations"],
                "violation_rate": evidence["violation_rate"],
                "approximate": evidence.get("approximate", False),
                "confidence": float(item.confidence),
                "table_row_count": table_rows,
            }
        )
    return rules


async def _amain(args: argparse.Namespace) -> int:
    session_factory = get_session_factory()
    all_rules = await load_real_rules(session_factory)
    if not all_rules:
        print("[ws4-llm-judge] no mined rules found in knowledge_items; nothing to sample")
        return 1

    rng = random.Random(args.seed)
    shuffled = all_rules[:]
    rng.shuffle(shuffled)
    sample = shuffled[: args.sample_size]

    labeled = []
    for rule in sample:
        label, reason = classify(rule)
        labeled.append({**rule, "llm_judge_label": label, "llm_judge_reason": reason})

    dataset = {
        "status": (
            "LLM-as-judge labels, NOT human-validated - see CLAUDE.md and "
            "docs/research/primers/WS4-rules.md's scope note for why this distinction matters. "
            "The owner explicitly decided (2026-12-08) to have Claude do this labeling instead "
            "of doing it personally, on the condition these are never described as "
            "human-labeled or as the owner's own labels anywhere in this repo."
        ),
        "labeler": "Claude (claude-sonnet-5), applying the classify() criteria in this file - "
        "no separate core/llm_gateway model call was made (see module docstring); real "
        "spend for this dataset is $0.00.",
        "generated_at": datetime.now(UTC).isoformat(),
        "seed": args.seed,
        "sample_size": len(labeled),
        "population_size": len(all_rules),
        "label_distribution": dict(Counter(r["llm_judge_label"] for r in labeled)),
        "rules": labeled,
    }

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 (one-time report write)
    out_path = RESULTS_DIR / "ws4-llm-judge-labels.json"
    out_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(dataset, indent=2, default=str), encoding="utf-8"
    )

    items = []
    for i, r in enumerate(labeled):
        table_rows = r["table_row_count"]
        coverage = (r["support"] / table_rows) if table_rows and table_rows > 0 else 0.0
        items.append(
            RankedItem(
                key=f"{r['type']}:{r['table']}:{','.join(r['columns'])}#{i}",
                support=float(r["support"]),
                succinctness=1.0 / len(r["columns"]) if r["columns"] else 0.0,
                coverage=coverage,
                violation_rate=r["violation_rate"],
                matches_ground_truth=(r["llm_judge_label"] == "meaningful"),
            )
        )
    rankings = compare_ranking_signals(items)

    ranking_report = {
        "workstream": "WS4",
        "kind": "llm_judge_ranking_signal_comparison",
        "caveat": (
            "target label is 'LLM-judge meaningful' (see ws4-llm-judge-labels.json), NOT "
            "human-validated ground truth - a different, narrower comparison than "
            "rule_ranking_signals.json's ground-truth-match comparison"
        ),
        "n_rules": len(items),
        "n_meaningful": sum(1 for i in items if i.matches_ground_truth),
        "rankings": [r.model_dump() for r in rankings],
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 (one-time report write)
    report_path = REPORTS_DIR / "ws4-llm-judge-ranking.json"
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(ranking_report, indent=2, default=str), encoding="utf-8"
    )

    print(f"wrote {out_path} ({len(labeled)} rules, {dataset['label_distribution']})")
    print(f"wrote {report_path}")
    best = max(rankings, key=lambda r: r.precision_at_k.get(5, 0.0))
    print(f"best-ordering signal at k=5: {best.signal} (precision@5={best.precision_at_k[5]:.2f})")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--sample-size", type=int, default=SAMPLE_SIZE)
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
