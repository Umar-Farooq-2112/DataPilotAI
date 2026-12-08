"""WS3 payload ablation (RESEARCH_PLAN.md section 4, WS3's "Questions": which signals matter -
names only, then stats, then samples, then relationships, then neighbor tables?).

Runs `core.analyzer.meanings.infer_table_meanings` - the real production code path - over a
representative subset of the BIRD mini_dev `superhero` connection's tables, across each cumulative
payload-richness variant (`core.analyzer.meanings.PayloadRichness`), real model, `--confirm`/
`EVAL_BUDGET_USD`-gated like every other real-spend eval in this package.

Each variant's generated column descriptions are scored against BIRD mini_dev's own
`database_description/*.csv` files using `tools.kb_eval.metrics.token_overlap_f1` (deterministic
unigram overlap - no semantic judgment claimed). **Caveat, stated here and repeated in the
handoff:** these CSV files are BIRD's own per-column descriptions, not ColSQL's gold set (ColSQL's
gold descriptions still have no confirmed public download location as of this writing, per
`docs/research/papers/wretblad2024-colsql.md` and `docs/research/handoff/WS3.md`'s "I can't yet
explain" checklist) - this is an honestly-labeled substitute reference, not ColSQL itself.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.meanings import PayloadRichness, infer_table_meanings
from core.analyzer.profiling import profile_table
from core.analyzer.queries import BoundedQueryBuilder
from core.common.db import get_session_factory
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import tenant_context
from core.connectors.base import TableSnapshot
from core.db_gateway.gateway import GatewayQueryExecutor, allowed_tables_from_row, get_connection
from core.engine import models as _engine_models  # noqa: F401 (registers `steps` for cost_entries' FK)
from core.llm_gateway.gateway import LLMGateway
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tools.kb_eval.budget_guard import check_budget
from tools.kb_eval.metrics import token_overlap_f1
from tools.kb_eval.relationship_eval import load_tables

REPORTS_DIR = Path("tests/evals/reports")

VARIANTS: tuple[PayloadRichness, ...] = (
    "names_only",
    "stats",
    "samples",
    "relationships",
    "neighbors",
)

# Representative subset: one large fact table (most columns, the main entity), one lookup table
# (small, label-set-only), one bridge table (pure FK pair, no descriptive columns of its own) -
# the three table *roles* WS3's primer flags as needing separate treatment, not an arbitrary pick.
DEFAULT_TABLES: tuple[str, ...] = ("superhero", "alignment", "hero_power")


class _EvalLlmContext:
    """Same pattern as `meanings_eval.py`'s `_EvalLlmContext` - see that module's docstring."""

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


def rough_token_estimate(num_tables: int, num_variants: int) -> int:
    """Same per-call shape as `meanings_eval.py` (~600 input tokens/table + 2048 output); richer
    variants (relationships/neighbors) add a modest amount of input, not accounted for here since
    this is an upper-bound estimate, not a measured number - the real spend is reported from
    `cost_entries` after the run, same as `injection_eval.py`."""
    return num_tables * num_variants * (600 + 2048)


def load_bird_descriptions(descriptions_dir: Path, table_name: str) -> dict[str, str]:
    """`original_column_name -> column_description` for one BIRD mini_dev table, from its
    `database_description/<table>.csv`. Stated plainly (per the module docstring and the
    handoff): this is BIRD's own description, used here as a substitute reference for ColSQL's
    gold set, not ColSQL itself."""
    path = descriptions_dir / f"{table_name}.csv"
    result: dict[str, str] = {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name = (row.get("original_column_name") or "").strip()
            description = (row.get("column_description") or "").strip()
            if name and description:
                result[name] = description
    return result


async def run_payload_ablation(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    llm: _EvalLlmContext,
    connection_id: str,
    descriptions_dir: Path,
    *,
    table_names: tuple[str, ...],
    sample_policy: str,
) -> dict[str, Any]:
    connection = await get_connection(session, connection_id)
    all_tables, snapshot_row = await load_tables(session, connection_id)
    allowed_tables = allowed_tables_from_row(snapshot_row)

    by_name = {t.name: t for t in all_tables}
    target_tables: list[TableSnapshot] = [by_name[name] for name in table_names if name in by_name]
    missing = [name for name in table_names if name not in by_name]

    executor = GatewayQueryExecutor(
        session=session,
        secrets=secrets,
        settings=settings,
        connection=connection,
        allowed_tables=allowed_tables,
    )
    builder = BoundedQueryBuilder(executor=executor, settings=settings)

    table_results = []
    for table in target_tables:
        profile = await profile_table(
            builder,
            table,
            estimated_rows=table.estimated_row_count or 0,
            max_rows=settings.analyzer_sample_rows,
        )
        gold = load_bird_descriptions(descriptions_dir, table.name)
        related = tuple(t for t in all_tables if t.qualified_name != table.qualified_name)

        variant_results = []
        for variant in VARIANTS:
            table_meaning, column_meanings = await infer_table_meanings(
                llm,
                table,
                profile,
                sample_policy=sample_policy,  # type: ignore[arg-type]
                payload_richness=variant,
                related_tables=related,
            )
            per_column_scores: list[dict[str, Any]] = []
            for cm in column_meanings:
                reference = gold.get(cm.name)
                if reference is None:
                    continue
                score = token_overlap_f1(cm.description, reference)
                per_column_scores.append(
                    {
                        "column": cm.name,
                        "generated": cm.description,
                        "bird_reference": reference,
                        "token_overlap_f1": score,
                    }
                )
            mean_score = (
                sum(c["token_overlap_f1"] for c in per_column_scores) / len(per_column_scores)
                if per_column_scores
                else None
            )
            variant_results.append(
                {
                    "variant": variant,
                    "columns_scored": len(per_column_scores),
                    "mean_token_overlap_f1": mean_score,
                    "per_column": per_column_scores,
                }
            )
        table_results.append({"table": table.qualified_name, "variants": variant_results})

    return {"tables": table_results, "tables_missing_from_snapshot": missing}


async def _real_spend_since(
    session_factory: async_sessionmaker[AsyncSession], tenant_id: str, since_iso: str
) -> dict[str, Any]:
    """Real spend, not an estimate (same honesty standard as WS3/WS6's handoffs)."""
    from datetime import datetime

    from sqlalchemy import select

    from core.llm_gateway.models import CostEntry

    since = datetime.fromisoformat(since_iso)
    async with session_factory() as session:
        stmt = select(CostEntry).where(
            CostEntry.tenant_id == tenant_id,
            CostEntry.purpose == "analyzer.meanings",
            CostEntry.created_at >= since,
        )
        rows = (await session.execute(stmt)).scalars().all()
    return {"real_cost_usd": sum(float(r.usd) for r in rows), "real_call_count": len(rows)}


async def _amain(args: argparse.Namespace) -> int:
    settings = get_settings()
    table_names = tuple(args.tables.split(","))

    if args.llm_provider == "real":
        from core.llm_gateway.cost import latest_price

        session_factory = get_session_factory()
        estimated_tokens = rough_token_estimate(len(table_names), len(VARIANTS))
        price = await latest_price(
            session_factory, provider_kind=args.provider_kind, model=args.model
        )
        estimated_cost = (
            0.0 if price is None else (estimated_tokens / 1_000_000) * float(price.input_per_mtok)
        )
        print(
            f"[budget] Part A payload ablation: approx. {estimated_tokens} tokens "
            f"({len(table_names)} tables x {len(VARIANTS)} variants), ${estimated_cost:.4f} at "
            f"{args.provider_kind}/{args.model} pricing"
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

    llm = _EvalLlmContext(gateway=gateway, tenant_id=args.tenant_id)

    from datetime import UTC, datetime

    run_started_at = datetime.now(UTC).isoformat()

    with tenant_context(args.tenant_id):
        async with run_session_factory() as session:
            results = await run_payload_ablation(
                session,
                secrets,
                settings,
                llm,
                args.connection_id,
                args.descriptions_dir,
                table_names=table_names,
                sample_policy=args.sample_policy,
            )

    spend = {"real_cost_usd": 0.0, "real_call_count": 0}
    if args.llm_provider == "real":
        spend = await _real_spend_since(run_session_factory, args.tenant_id, run_started_at)

    report = {
        "workstream": "WS3",
        "kind": "payload_ablation",
        "connection_id": args.connection_id,
        "llm_provider": args.llm_provider,
        "sample_policy": args.sample_policy,
        "model": args.model if args.llm_provider == "real" else None,
        "variants": list(VARIANTS),
        "reference_caveat": (
            "scored against BIRD mini_dev's own database_description/*.csv files, a substitute "
            "for ColSQL's gold descriptions (no confirmed public download location), not ColSQL "
            "itself"
        ),
        **spend,
        **results,
    }

    def _write_report() -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = REPORTS_DIR / f"ws3-payload-ablation-{args.label}.json"
        out_path.write_text(json.dumps(report, indent=2, default=str))
        return out_path

    out_path = await asyncio.to_thread(_write_report)
    summary = {
        "tables": [
            {
                "table": t["table"],
                "variants": [
                    {k: v for k, v in variant.items() if k != "per_column"}
                    for variant in t["variants"]
                ],
            }
            for t in report["tables"]
        ],
        **{k: v for k, v in report.items() if k not in ("tables",)},
    }
    print(json.dumps(summary, indent=2, default=str))
    print(f"wrote {out_path}")
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "WS3 payload ablation: names_only/stats/samples/relationships/neighbors, scored "
            "against BIRD mini_dev's own database_description CSVs (a ColSQL substitute, not "
            "ColSQL itself)."
        )
    )
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument(
        "--descriptions-dir",
        type=Path,
        required=True,
        help="path to the BIRD mini_dev superhero/database_description directory",
    )
    parser.add_argument("--llm-provider", choices=["fake", "real"], default="fake")
    parser.add_argument("--confirm", action="store_true", help="required to spend real LLM budget")
    parser.add_argument("--provider-kind", default="azure_openai")
    parser.add_argument("--model", default="gpt-5-mini")
    parser.add_argument("--tables", default=",".join(DEFAULT_TABLES))
    parser.add_argument(
        "--sample-policy", choices=["stats_only", "masked_pii", "raw"], default="masked_pii"
    )
    parser.add_argument("--label", default="bird-superhero")
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
