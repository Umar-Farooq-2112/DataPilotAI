"""WS3 baseline (research upgrade track): runs `core.analyzer.meanings.infer_table_meanings` - the
real production code path, not a reimplementation - over a connection's tables and writes a
report of what it produced. `--llm-provider fake` costs nothing (SPEC-020's fake-provider-first
rule) and validates the whole pipeline end to end; `--llm-provider real` requires `--confirm` and
is checked against `EVAL_BUDGET_USD` before any gateway call, same discipline as
`tools/kb_eval/run.py` and the provider guard built after the 2026-12-07 incident.

This is a baseline run only (RESEARCH_PLAN.md section 2's first eval step, before any ADR or
variant comparison): it reports what the current system produces, not a quality score against a
gold reference. ColSQL's own gold column descriptions have no confirmed public download location
as of this writing (see docs/research/papers/wretblad2024-colsql.md) - scoring against them, or
against an owner-labeled sample, is a later step, not skipped silently here.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.meanings import SamplePolicy, infer_table_meanings
from core.analyzer.profiling import profile_table
from core.analyzer.queries import BoundedQueryBuilder
from core.common.db import get_session_factory
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import tenant_context
from core.db_gateway.gateway import GatewayQueryExecutor, allowed_tables_from_row, get_connection
from core.engine import models as _engine_models  # noqa: F401 (registers `steps` for cost_entries' FK)
from core.llm_gateway.gateway import LLMGateway
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tools.kb_eval.budget_guard import check_budget
from tools.kb_eval.relationship_eval import load_tables

REPORTS_DIR = Path("tests/evals/reports")


class _EvalLlmContext:
    """Like `core.engine.llmcontext.EngineLlmContext`, but for a call made outside any real
    engine run: `run_id`/`step_id` are `None` (both nullable, `ON DELETE SET NULL`, on
    `cost_entries` - `EngineLlmContext` itself keeps them required since the engine always has a
    real run/step, so this script doesn't reuse or loosen that class)."""

    def __init__(self, gateway: LLMGateway, tenant_id: str) -> None:
        self._gateway = gateway
        self._tenant_id = tenant_id

    async def generate(
        self,
        tier: str,
        *,
        prompt: str,
        response_schema: dict[str, Any] | None,
        max_output_tokens: int,
        purpose: str = "kb_eval",
    ) -> dict[str, Any]:
        request = GenerateRequest(
            model="",
            messages=[Message(role="user", content=[TextPart(text=prompt)])],
            max_output_tokens=max_output_tokens,
            response_schema=response_schema,
            context=CallContext(tenant_id=self._tenant_id, purpose=purpose),
        )
        response = await self._gateway.generate(tier, request)  # type: ignore[arg-type]
        return {
            "output": response.parsed if response.parsed is not None else {"text": response.text},
            "usage": response.usage.model_dump(),
        }


def rough_token_estimate(num_tables: int) -> int:
    """Same shape as `run.py`'s own estimate (~600 input tokens/table + 2048 output), flagged as
    approximate wherever printed - not a measured number."""
    return num_tables * (600 + 2048)


async def run_meanings_baseline(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    llm: _EvalLlmContext,
    connection_id: str,
    *,
    sample_policy: SamplePolicy,
    max_tables: int,
) -> list[dict[str, Any]]:
    connection = await get_connection(session, connection_id)
    tables, snapshot_row = await load_tables(session, connection_id)
    allowed_tables = allowed_tables_from_row(snapshot_row)
    real_tables = [t for t in tables if t.kind in ("table", "partitioned_table")][:max_tables]

    executor = GatewayQueryExecutor(
        session=session,
        secrets=secrets,
        settings=settings,
        connection=connection,
        allowed_tables=allowed_tables,
    )
    builder = BoundedQueryBuilder(executor=executor, settings=settings)

    results: list[dict[str, Any]] = []
    for table in real_tables:
        profile = await profile_table(
            builder,
            table,
            estimated_rows=table.estimated_row_count or 0,
            max_rows=settings.analyzer_sample_rows,
        )
        table_meaning, column_meanings = await infer_table_meanings(
            llm, table, profile, sample_policy=sample_policy
        )
        results.append(
            {
                "table": table.qualified_name,
                "table_meaning": table_meaning.model_dump(mode="json"),
                "columns": [c.model_dump(mode="json") for c in column_meanings],
            }
        )
    return results


async def _amain(args: argparse.Namespace) -> int:
    settings = get_settings()

    if args.llm_provider == "real":
        from core.llm_gateway.cost import latest_price

        session_factory = get_session_factory()
        estimated_tokens = rough_token_estimate(args.max_tables)
        price = await latest_price(
            session_factory, provider_kind=args.provider_kind, model=args.model
        )
        estimated_cost = (
            0.0 if price is None else (estimated_tokens / 1_000_000) * float(price.input_per_mtok)
        )
        print(
            f"[budget] approx. {estimated_tokens} tokens ({args.max_tables} tables), "
            f"${estimated_cost:.4f} at {args.provider_kind}/{args.model} pricing"
        )
        decision = check_budget(
            estimated_cost_usd=estimated_cost,
            eval_budget_usd=settings.eval_budget_usd,
            confirm=args.confirm,
            provider_is_fake=False,
        )
        print(f"[budget] {decision.reason}")
        if not decision.proceed:
            return 1
    else:
        # Unlike `run.py` (which starts a real engine run that reads `model_routes` from the DB,
        # independent of this CLI's own flag - the exact shape of the 2026-12-07 incident), this
        # harness calls `infer_table_meanings` directly with a gateway it constructs itself: when
        # `--llm-provider fake`, that gateway is `use_fake_gateway()`'s fully in-memory fake
        # provider below, which cannot reach a real model regardless of `model_routes`'s DB
        # state. The provider guard's `model_routes` check does not apply to this code path.
        decision = check_budget(
            estimated_cost_usd=0.0, eval_budget_usd=None, confirm=True, provider_is_fake=True
        )
        print(f"[budget] {decision.reason}")

    master_key = settings.secrets_master_key.get_secret_value()
    secrets = LocalFileSecretsStore(settings.secrets_file, master_key)
    run_session_factory: async_sessionmaker[AsyncSession] = get_session_factory()

    if args.llm_provider == "fake":
        from core.llm_gateway.testing import use_fake_gateway

        handle = use_fake_gateway()
        gateway: LLMGateway = handle.gateway
    else:
        from core.llm_gateway import get_gateway

        gateway = get_gateway()

    llm = _EvalLlmContext(gateway=gateway, tenant_id=args.tenant_id)

    with tenant_context(args.tenant_id):
        async with run_session_factory() as session:
            results = await run_meanings_baseline(
                session,
                secrets,
                settings,
                llm,
                args.connection_id,
                sample_policy=args.sample_policy,
                max_tables=args.max_tables,
            )

    report = {
        "workstream": "WS3",
        "kind": "baseline_run",
        "connection_id": args.connection_id,
        "llm_provider": args.llm_provider,
        "sample_policy": args.sample_policy,
        "tables_processed": len(results),
        "results": results,
    }

    def _write_report() -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = REPORTS_DIR / f"ws3-meanings-{args.label}.json"
        out_path.write_text(json.dumps(report, indent=2, default=str))
        return out_path

    out_path = await asyncio.to_thread(_write_report)
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2))
    print(f"wrote {out_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="WS3 baseline: run kb_meanings' real code path over a connection, no scoring"
    )
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--llm-provider", choices=["fake", "real"], default="fake")
    parser.add_argument("--confirm", action="store_true", help="required to spend real LLM budget")
    parser.add_argument("--provider-kind", default="azure_openai")
    parser.add_argument("--model", default="gpt-5-mini-sideproject")
    parser.add_argument("--max-tables", type=int, default=5)
    parser.add_argument(
        "--sample-policy", choices=["stats_only", "masked_pii", "raw"], default="masked_pii"
    )
    parser.add_argument("--label", default="baseline")
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
