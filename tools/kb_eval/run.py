"""The generic eval runner CLI (SPEC-020 R3/R6/R9).

Starts a real `analysis` run through `core.analyzer.trigger.start_analysis` - the same path
`POST /v1/connections/{id}/analyze` uses - so no engine behavior is reimplemented here. An
already-running `apps/worker` process claims and executes the queued steps; this script only
starts the run, polls `runs.status` until terminal, then scores the resulting `knowledge_items`
against a ground-truth fixture and writes a JSON report to `tests/evals/reports/`.

Creating connections is the product's job (`POST /v1/connections`), not this tool's - pass an
already-registered, already-`ready` connection id with `--connection-id`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import select

from core.analyzer.models import KnowledgeItem
from core.analyzer.trigger import start_analysis
from core.common.db import get_session_factory
from core.common.settings import get_settings
from core.common.tenancy import tenant_context
from core.engine.models import Run
from core.llm_gateway.cost import latest_price
from core.llm_gateway.models import ModelRoute
from tools.kb_eval.budget_guard import check_budget
from tools.kb_eval.databases import get_database
from tools.kb_eval.provider_guard import ANALYZER_TIERS, non_fake_tiers

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}
REPORTS_DIR = Path("tests/evals/reports")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SPEC-020 kb_eval: run and score the analyzer pipeline against one database"
    )
    parser.add_argument("--db", required=True, help="registry name, e.g. pagila (see databases.py)")
    parser.add_argument("--connection-id", help="an existing, ready connection to analyze")
    parser.add_argument("--tenant-id", help="the tenant that owns --connection-id")
    parser.add_argument("--ground-truth", type=Path, help="path to a ground-truth JSON file")
    parser.add_argument("--llm-provider", choices=["fake", "real"], default="fake")
    parser.add_argument("--confirm", action="store_true", help="required to spend real LLM budget")
    parser.add_argument("--provider-kind", default="azure_openai")
    parser.add_argument("--model", default="gpt-5-mini-sideproject")
    parser.add_argument(
        "--assume-tables",
        type=int,
        default=20,
        help="used only for the pre-flight cost estimate when no measured table count exists yet"
        " - this is a rough, declared approximation, not a measured number",
    )
    parser.add_argument("--poll-interval-s", type=float, default=2.0)
    parser.add_argument("--timeout-s", type=float, default=600.0)
    parser.add_argument("--label", default="run")
    return parser.parse_args(argv)


def rough_token_estimate(assumed_tables: int) -> int:
    """Per AUDIT.md: ~1 `kb_meanings` call/table (<=60 cols), `max_output_tokens=2048`; ~600
    input tokens/table (name + per-column stats) is added as a rough estimate. Flagged as
    approximate wherever it's printed - it is not a measured number."""
    return assumed_tables * (600 + 2048)


async def estimate_and_check(args: argparse.Namespace) -> bool:
    """Returns True if the run may proceed. Prints the estimate either way (R6)."""
    if args.llm_provider == "fake":
        decision = check_budget(
            estimated_cost_usd=0.0, eval_budget_usd=None, confirm=True, provider_is_fake=True
        )
        print(f"[budget] {decision.reason}")
        return decision.proceed

    settings = get_settings()
    session_factory = get_session_factory()
    estimated_tokens = rough_token_estimate(args.assume_tables)
    price = await latest_price(session_factory, provider_kind=args.provider_kind, model=args.model)
    estimated_cost = (
        0.0 if price is None else (estimated_tokens / 1_000_000) * float(price.input_per_mtok)
    )
    print(
        f"[budget] approx. {estimated_tokens} tokens (assuming {args.assume_tables} tables, "
        f"not measured), ${estimated_cost:.4f} at {args.provider_kind}/{args.model} pricing"
    )
    decision = check_budget(
        estimated_cost_usd=estimated_cost,
        eval_budget_usd=settings.eval_budget_usd,
        confirm=args.confirm,
        provider_is_fake=False,
    )
    print(f"[budget] {decision.reason}")
    return decision.proceed


async def fetch_analyzer_tier_providers(
    session_factory: Any, tenant_id: str
) -> dict[str, str | None]:
    """The DB-touching half of the provider guard (incident of 2026-12-07): reads each analyzer
    tier's position-0 `model_routes.provider_name`. Pure decision logic lives in
    `tools.kb_eval.provider_guard.non_fake_tiers`, which this feeds."""
    async with session_factory() as session:
        routes: dict[str, str | None] = {}
        for tier in ANALYZER_TIERS:
            stmt = (
                select(ModelRoute)
                .where(ModelRoute.tenant_id == tenant_id, ModelRoute.tier == tier)
                .order_by(ModelRoute.position)
                .limit(1)
            )
            route = (await session.execute(stmt)).scalars().first()
            routes[tier] = route.provider_name if route is not None else None
        return routes


async def run_and_wait(args: argparse.Namespace) -> Run:
    session_factory = get_session_factory()
    assert args.connection_id is not None
    assert args.tenant_id is not None

    with tenant_context(args.tenant_id):
        async with session_factory() as session:
            run = await start_analysis(session, args.connection_id, actor="kb_eval")
            await session.commit()
            run_id = run.id

    elapsed = 0.0
    while elapsed < args.timeout_s:
        async with session_factory() as session:
            current = await session.get(Run, run_id)
            assert current is not None
            if current.status in TERMINAL_STATUSES:
                return current
        await asyncio.sleep(args.poll_interval_s)
        elapsed += args.poll_interval_s
    raise TimeoutError(f"run {run_id} did not reach a terminal state within {args.timeout_s}s")


async def score(args: argparse.Namespace, run: Run) -> dict[str, Any]:
    session_factory = get_session_factory()
    async with session_factory() as session:
        items = (
            await session.execute(
                select(KnowledgeItem).where(KnowledgeItem.connection_id == args.connection_id)
            )
        ).scalars().all()

    predicted_by_kind: dict[str, set[str]] = {}
    for item in items:
        predicted_by_kind.setdefault(item.kind, set()).add(item.subject)

    ground_truth: dict[str, list[str]] = {}
    if args.ground_truth and args.ground_truth.exists():
        ground_truth = json.loads(args.ground_truth.read_text())

    from tools.kb_eval.metrics import precision_recall_f1

    report: dict[str, Any] = {
        "db": args.db,
        "connection_id": args.connection_id,
        "run_id": run.id,
        "run_status": run.status,
        "llm_provider": args.llm_provider,
        "item_counts": {kind: len(subjects) for kind, subjects in predicted_by_kind.items()},
        "kinds": {},
    }
    for kind, expected_subjects in ground_truth.items():
        predicted = predicted_by_kind.get(kind, set())
        metric = precision_recall_f1(predicted, set(expected_subjects))
        report["kinds"][kind] = metric.model_dump()
    return report


async def _amain(args: argparse.Namespace) -> int:
    db_spec = get_database(args.db)
    if not db_spec.available:
        print(f"{args.db} is not available yet: {db_spec.note}")
        return 1

    if not await estimate_and_check(args):
        return 1

    if args.connection_id is None:
        print("no --connection-id given: pre-flight budget check only, no run started")
        return 0
    if args.tenant_id is None:
        print("--tenant-id is required alongside --connection-id")
        return 1

    if args.llm_provider == "fake":
        session_factory = get_session_factory()
        routes = await fetch_analyzer_tier_providers(session_factory, args.tenant_id)
        bad_tiers = non_fake_tiers(routes)
        if bad_tiers:
            print(
                f"[guard] refusing to start: --llm-provider fake requires every analyzer tier "
                f"route ({ANALYZER_TIERS}) to be the 'fake' provider, but {bad_tiers} resolve to "
                f"{[routes.get(t) for t in bad_tiers]}. Point those model_routes rows at a 'fake' "
                "provider before running with --llm-provider fake, or pass --llm-provider real "
                "--confirm if you mean to spend real budget."
            )
            return 1

    run = await run_and_wait(args)
    report = await score(args, run)

    def _write_report() -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        path = REPORTS_DIR / f"{args.db}-{args.label}.json"
        path.write_text(json.dumps(report, indent=2, default=str))
        return path

    report_path = await asyncio.to_thread(_write_report)
    print(f"wrote {report_path}")
    return 0 if run.status == "succeeded" else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    sys.exit(main())
