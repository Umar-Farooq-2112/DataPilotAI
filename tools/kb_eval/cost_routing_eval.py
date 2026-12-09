"""WS6 item 3 (`docs/research/primers/WS6-gateway-security.md`): cost/latency comparison of
today's single-tier routing (`infer_table_meanings` always calls `"mid"`) against a
cascade variant (call `"small"` first; escalate to `"mid"` only if a cheap structural check
fails), over the real `infer_table_meanings` code path - same harness pattern as
`meanings_eval.py`/`injection_eval.py`, not a reimplementation.

Owner-delegated decision (2026-12-09, once the `luna` small-tier deployment was provisioned):
of the three cascade/routing shapes read for this workstream - FrugalGPT's per-query
cascade, RouteLLM's/BARGAIN's upfront classify-then-route - the per-query cascade fits
Datapilot's synchronous, per-engine-step call pattern best: it needs no training data or
upfront classifier (which RouteLLM/BARGAIN both require and this project has none of for this
task), and degrades to exactly today's behavior (escalate every time) if the cheap check is
too strict. The escalation check is intentionally free: the model's own self-reported
`confidence` field (already part of `RESPONSE_SCHEMA`, already paid for in today's single
call) plus a structural completeness check (every column got a non-empty description) - no
extra LLM judge call, which would defeat the point of a *cheap* tier's savings.

This is a baseline run only: it reports real cost/latency/quality-proxy numbers for both
variants on the dev split (`datapilot_store_small`), gated by `--confirm`/`EVAL_BUDGET_USD`
like every other real-spend eval script here. It is not the ADR - the ADR
(`docs/adr/ADR-0NN-ws6-cost-routing.md`) is written from these numbers, not before them.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.meanings import ColumnMeaning, TableMeaning, infer_table_meanings
from core.analyzer.profiling import TableProfile, profile_table
from core.analyzer.queries import BoundedQueryBuilder
from core.common.db import get_session_factory
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import tenant_context
from core.db_gateway.gateway import GatewayQueryExecutor, allowed_tables_from_row, get_connection
from core.engine import models as _engine_models  # noqa: F401 (registers `steps` for cost_entries' FK)
from core.llm_gateway.gateway import LLMGateway
from core.llm_gateway.models import CostEntry
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tools.kb_eval.budget_guard import check_budget
from tools.kb_eval.metrics import token_overlap_f1
from tools.kb_eval.relationship_eval import load_tables

REPORTS_DIR = Path("tests/evals/reports")

CONFIDENCE_ESCALATION_THRESHOLD = 0.6
MIN_DESCRIPTION_CHARS = 5


class _EvalLlmContext:
    """Same pattern as `meanings_eval.py`'s `_EvalLlmContext`."""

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
    """Up to 2 calls per table in the cascade variant (small, then maybe mid) plus 1 for the
    mid-only variant: ~3 calls/table worst case, same per-call shape as `meanings_eval.py`."""
    return num_tables * 3 * (600 + 2048)


def needs_escalation(table_meaning: TableMeaning, column_meanings: list[ColumnMeaning]) -> bool:
    """The cascade's cheap, $0 escalation check: the model's own self-reported `confidence`
    (already in `RESPONSE_SCHEMA`, already paid for) plus a structural completeness check - no
    extra LLM judge call, which would defeat the point of routing to a cheaper tier at all."""
    if table_meaning.confidence < CONFIDENCE_ESCALATION_THRESHOLD:
        return True
    if len(table_meaning.description.strip()) < MIN_DESCRIPTION_CHARS:
        return True
    for column in column_meanings:
        if column.confidence < CONFIDENCE_ESCALATION_THRESHOLD:
            return True
        if len(column.description.strip()) < MIN_DESCRIPTION_CHARS:
            return True
    return False


def meaning_text(table_meaning: TableMeaning, column_meanings: list[ColumnMeaning]) -> str:
    return " ".join([table_meaning.description] + [c.description for c in column_meanings])


async def _timed_infer(
    llm: _EvalLlmContext,
    table: Any,
    profile: TableProfile,
    *,
    sample_policy: str,
    tier: str,
    purpose: str,
) -> tuple[TableMeaning, list[ColumnMeaning], int]:
    start = time.monotonic()
    table_meaning, column_meanings = await infer_table_meanings(
        llm,
        table,
        profile,
        sample_policy=sample_policy,  # type: ignore[arg-type]
        tier=tier,
        purpose=purpose,
    )
    latency_ms = int((time.monotonic() - start) * 1000)
    return table_meaning, column_meanings, latency_ms


async def run_cost_routing_eval(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    gateway: LLMGateway,
    tenant_id: str,
    connection_id: str,
    *,
    sample_policy: str,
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

        mid_llm = _EvalLlmContext(gateway=gateway, tenant_id=tenant_id)
        mid_meaning, mid_columns, mid_latency_ms = await _timed_infer(
            mid_llm, table, profile, sample_policy=sample_policy, tier="mid",
            purpose="ws6_cost_eval.mid",
        )

        small_llm = _EvalLlmContext(gateway=gateway, tenant_id=tenant_id)
        small_meaning, small_columns, small_latency_ms = await _timed_infer(
            small_llm, table, profile, sample_policy=sample_policy, tier="small",
            purpose="ws6_cost_eval.small",
        )
        escalated = needs_escalation(small_meaning, small_columns)

        cascade_latency_ms = (
            small_latency_ms + mid_latency_ms if escalated else small_latency_ms
        )

        quality_f1 = token_overlap_f1(
            meaning_text(small_meaning, small_columns), meaning_text(mid_meaning, mid_columns)
        )

        results.append(
            {
                "table": table.qualified_name,
                "mid_only": {"latency_ms": mid_latency_ms, "purpose": "ws6_cost_eval.mid"},
                "small_only": {
                    "latency_ms": small_latency_ms,
                    "purpose": "ws6_cost_eval.small",
                    "confidence_table": small_meaning.confidence,
                    "quality_f1_vs_mid": quality_f1,
                },
                "cascade": {
                    "escalated": escalated,
                    "latency_ms": cascade_latency_ms,
                    "equals_mid_output": escalated,
                },
            }
        )
    return results


async def _real_spend_by_purpose(
    session_factory: async_sessionmaker[AsyncSession], tenant_id: str, since_iso: str
) -> dict[str, dict[str, Any]]:
    from datetime import datetime

    since = datetime.fromisoformat(since_iso)
    async with session_factory() as session:
        stmt = select(CostEntry).where(
            CostEntry.tenant_id == tenant_id,
            CostEntry.purpose.in_(["ws6_cost_eval.mid", "ws6_cost_eval.small"]),
            CostEntry.created_at >= since,
        )
        rows = (await session.execute(stmt)).scalars().all()
    by_purpose: dict[str, dict[str, Any]] = {}
    for purpose in ("ws6_cost_eval.mid", "ws6_cost_eval.small"):
        matching = [r for r in rows if r.purpose == purpose]
        by_purpose[purpose] = {
            "real_cost_usd": sum(float(r.usd) for r in matching),
            "real_call_count": len(matching),
            # Tokens are recorded regardless of whether a `model_prices` row exists for this
            # model (`record_cost_entry` writes `usd=0.0` and logs `missing_price` when it
            # doesn't - see core/llm_gateway/cost.py) - kept here so a model with no priced row
            # yet (e.g. a newly provisioned deployment) still shows a real, honest comparison
            # instead of a silent $0.00 that looks like "free."
            "real_input_tokens": sum(r.tokens_in for r in matching),
            "real_output_tokens": sum(r.tokens_out for r in matching),
            "priced": any(float(r.usd) > 0 for r in matching),
        }
    return by_purpose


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
            f"[budget] approx. {estimated_tokens} tokens ({args.max_tables} tables, "
            f"up to 3 calls/table), ${estimated_cost:.4f} at {args.provider_kind}/{args.model} "
            "pricing (mid-tier price used as a conservative upper bound)"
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

    from datetime import UTC, datetime

    run_started_at = datetime.now(UTC).isoformat()

    with tenant_context(args.tenant_id):
        async with run_session_factory() as session:
            results = await run_cost_routing_eval(
                session,
                secrets,
                settings,
                gateway,
                args.tenant_id,
                args.connection_id,
                sample_policy=args.sample_policy,
                max_tables=args.max_tables,
            )

    spend_by_purpose: dict[str, dict[str, Any]] = {}
    if args.llm_provider == "real":
        spend_by_purpose = await _real_spend_by_purpose(
            run_session_factory, args.tenant_id, run_started_at
        )

    mid_stats = spend_by_purpose.get("ws6_cost_eval.mid", {})
    small_stats = spend_by_purpose.get("ws6_cost_eval.small", {})
    mid_only_cost = mid_stats.get("real_cost_usd", 0.0)
    small_cost = small_stats.get("real_cost_usd", 0.0)
    small_is_priced = small_stats.get("priced", False)
    escalated_count = sum(1 for r in results if r["cascade"]["escalated"])
    cascade_cost = small_cost + mid_only_cost * (escalated_count / len(results) if results else 0)

    report = {
        "workstream": "WS6",
        "kind": "cost_routing_eval",
        "connection_id": args.connection_id,
        "llm_provider": args.llm_provider,
        "sample_policy": args.sample_policy,
        "tables_processed": len(results),
        "escalated_count": escalated_count,
        "escalation_rate": (escalated_count / len(results)) if results else None,
        "spend_by_purpose": spend_by_purpose,
        "mid_only_total_cost_usd": mid_only_cost,
        "cascade_approx_total_cost_usd": cascade_cost if small_is_priced else None,
        "cascade_cost_note": (
            None
            if small_is_priced
            else (
                "small tier has no model_prices row yet - cascade_approx_total_cost_usd is "
                "unpriced (None), not zero; compare real_input_tokens/real_output_tokens in "
                "spend_by_purpose instead until a real price is added"
            )
        ),
        "results": results,
    }

    def _write_report() -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        suffix = f"-{args.label}" if args.label else ""
        out_path = REPORTS_DIR / f"ws6-cost-routing{suffix}.json"
        out_path.write_text(json.dumps(report, indent=2, default=str))
        return out_path

    out_path = await asyncio.to_thread(_write_report)
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, indent=2, default=str))
    print(f"wrote {out_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "WS6 item 3: cost/latency comparison of single-tier (mid) routing vs. a "
            "small-first cascade, against the real infer_table_meanings code path."
        )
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
    parser.add_argument("--label", default="")
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
