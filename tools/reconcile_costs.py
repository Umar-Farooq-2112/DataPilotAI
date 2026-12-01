"""`python -m tools.reconcile_costs --from 2026-11-01 --to 2026-12-01 [--csv export.csv]` (SPEC-014
R8/AC13): prints the ledger's per-provider/model totals for `[--from, --to)`, and, if a provider
usage export CSV is given, the difference against it per model and exits non-zero if any model's
`usd`-equivalent cost differs by more than 1%.

CSV columns (documented, simple): `date,model,input_tokens,output_tokens` -- one row per
day/model, the same shape every provider's usage/billing export page can produce manually if it
has no API. `docs/runbooks/troubleshooting.md` documents, per provider, where to find that page.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select

from core.common.db import session_scope
from core.common.models import Tenant
from core.llm_gateway.cost import latest_price
from core.llm_gateway.models import LlmProvider
from core.llm_gateway.reconcile import ProviderModelTotals, reconcile

DIFF_THRESHOLD_PCT = 1.0


@dataclass(frozen=True)
class CsvModelTotals:
    model: str
    input_tokens: int
    output_tokens: int


def _parse_date(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def load_csv_totals(path: str) -> dict[str, CsvModelTotals]:
    """Sums `input_tokens`/`output_tokens` per `model` across every row in the export."""
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            model = row["model"]
            totals[model][0] += int(row["input_tokens"])
            totals[model][1] += int(row["output_tokens"])
    return {
        model: CsvModelTotals(model=model, input_tokens=t[0], output_tokens=t[1])
        for model, t in totals.items()
    }


async def _provider_kind(tenant_id: str, provider_name: str) -> str | None:
    """`ProviderModelTotals.provider` is `cost_entries.provider` (a configured provider's *name*,
    e.g. "openai-prod"), but `model_prices` is keyed by provider *kind* (e.g. "openai") -- this
    resolves one to the other via the `llm_providers` row, the same way the gateway itself does
    at call time (`core.llm_gateway.sql_ports`)."""
    async with session_scope() as session:
        result = await session.execute(
            select(LlmProvider.kind).where(
                LlmProvider.tenant_id == tenant_id, LlmProvider.name == provider_name
            )
        )
        return result.scalar_one_or_none()


async def _estimate_usd(
    tenant_id: str, provider_name: str, model: str, *, input_tokens: int, output_tokens: int
) -> float:
    from core.common.db import get_session_factory
    from core.llm_gateway.cost import compute_usd

    provider_kind = await _provider_kind(tenant_id, provider_name)
    if provider_kind is None:
        return 0.0
    price = await latest_price(get_session_factory(), provider_kind=provider_kind, model=model)
    if price is None:
        return 0.0
    return compute_usd(
        price, input_tokens=input_tokens, output_tokens=output_tokens, cached_input_tokens=0
    )


def print_ledger_totals(totals: list[ProviderModelTotals]) -> None:
    print(
        f"{'provider':<20}{'model':<24}{'calls':>8}{'tokens_in':>12}{'tokens_out':>12}{'usd':>12}"
    )
    for row in totals:
        print(
            f"{row.provider:<20}{row.model:<24}{row.calls:>8}{row.tokens_in:>12}"
            f"{row.tokens_out:>12}{row.usd:>12.4f}"
        )


async def run(*, start: datetime, end: datetime, csv_path: str | None) -> int:
    async with session_scope() as session:
        tenant = (await session.execute(select(Tenant).limit(1))).scalars().first()
        assert tenant is not None, "no tenant configured; run `make bootstrap`"
        totals = await reconcile(session, tenant_id=tenant.id, start=start, end=end)

    print_ledger_totals(totals)

    if csv_path is None:
        return 0

    csv_totals = load_csv_totals(csv_path)
    by_model: dict[str, ProviderModelTotals] = {}
    for row in totals:
        by_model.setdefault(row.model, row)
        if row.model in by_model and by_model[row.model] is not row:
            # Two providers serving the same model name: sum them for the comparison.
            existing = by_model[row.model]
            by_model[row.model] = ProviderModelTotals(
                provider="(multiple)",
                model=row.model,
                calls=existing.calls + row.calls,
                tokens_in=existing.tokens_in + row.tokens_in,
                tokens_out=existing.tokens_out + row.tokens_out,
                cached_tokens=existing.cached_tokens + row.cached_tokens,
                usd=existing.usd + row.usd,
            )

    print(f"\n{'model':<24}{'ledger_usd':>14}{'csv_usd':>14}{'diff_pct':>12}")
    worst_diff_pct = 0.0
    for model in sorted(set(by_model) | set(csv_totals)):
        ledger = by_model.get(model)
        csv_row = csv_totals.get(model)
        ledger_usd = ledger.usd if ledger else 0.0
        if csv_row is None:
            print(f"{model:<24}{ledger_usd:>14.4f}{'(not in csv)':>14}{'--':>12}")
            continue
        provider_name = ledger.provider if ledger else ""
        csv_usd = await _estimate_usd(
            tenant.id,
            provider_name,
            model,
            input_tokens=csv_row.input_tokens,
            output_tokens=csv_row.output_tokens,
        )
        diff_pct = (
            abs(ledger_usd - csv_usd) / csv_usd * 100 if csv_usd else (100.0 if ledger_usd else 0.0)
        )
        worst_diff_pct = max(worst_diff_pct, diff_pct)
        print(f"{model:<24}{ledger_usd:>14.4f}{csv_usd:>14.4f}{diff_pct:>11.2f}%")

    if worst_diff_pct > DIFF_THRESHOLD_PCT:
        print(
            f"\nFAIL: largest model difference {worst_diff_pct:.2f}% exceeds {DIFF_THRESHOLD_PCT}%"
        )
        return 1
    print(f"\nOK: every model within {DIFF_THRESHOLD_PCT}%")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="start", required=True, type=_parse_date)
    parser.add_argument("--to", dest="end", required=True, type=_parse_date)
    parser.add_argument("--csv", dest="csv_path", default=None)
    args = parser.parse_args(argv)
    return asyncio.run(run(start=args.start, end=args.end, csv_path=args.csv_path))


if __name__ == "__main__":
    sys.exit(main())
