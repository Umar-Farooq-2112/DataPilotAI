"""WS2 baseline (SPEC-020's successor workstream): scores `core.analyzer.relationships`'
inferred-candidate mechanism alone, with every declared FK hidden from it (`declared=[]`), against
the connection's real declared FKs as ground truth. Deterministic, no LLM, zero cost - uses the
real `core.db_gateway`/`core.analyzer` code paths, not a reimplementation, per the hard rule that
only `core/db_gateway` and `core/connectors` talk to customer databases.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.models import SchemaSnapshot as SchemaSnapshotRow
from core.analyzer.persist import relationship_subject
from core.analyzer.queries import BoundedQueryBuilder
from core.analyzer.relationships import mine_inferred_relationships
from core.common.db import get_session_factory
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import tenant_context
from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.db_gateway.gateway import (
    GatewayQueryExecutor,
    allowed_tables_from_row,
    get_connection,
    get_latest_schema_snapshot,
)
from tools.kb_eval.metrics import bootstrap_ci, precision_recall_f1


async def load_tables(
    session: AsyncSession, connection_id: str
) -> tuple[list[TableSnapshot], SchemaSnapshotRow]:
    row = await get_latest_schema_snapshot(session, connection_id)
    if row is None:
        raise ValueError(f"no schema snapshot for {connection_id}; run kb_snapshot (analyze) first")
    snapshot = SchemaSnapshot.model_validate(row.snapshot)
    return list(snapshot.tables), row


async def infer_relationships_blind(
    session: AsyncSession,
    secrets: SecretsStore,
    settings: Settings,
    connection_id: str,
) -> list[str]:
    """The inferred-candidate mechanism's output alone, as relationship subject keys, with every
    declared FK hidden from it (as if the schema had none declared) - this is what WS2 measures,
    distinct from the trivial declared-FK passthrough which is always confidence 1.0 by
    construction."""
    connection = await get_connection(session, connection_id)
    tables, snapshot_row = await load_tables(session, connection_id)
    allowed_tables = allowed_tables_from_row(snapshot_row)

    executor = GatewayQueryExecutor(
        session=session,
        secrets=secrets,
        settings=settings,
        connection=connection,
        allowed_tables=allowed_tables,
    )
    builder = BoundedQueryBuilder(executor=executor, settings=settings)
    # Real row estimates from the snapshot (not {}): without these, `builder.plan()` assumes every
    # table has 0 rows and never applies TABLESAMPLE, so a large table's overlap-check query can
    # exceed the gateway's plan-cost cap - harmless on small dev databases (Pagila, Chinook), but a
    # real bug found end to end against airlines' larger tables.
    row_estimates = {
        t.qualified_name: t.estimated_row_count for t in tables if t.estimated_row_count is not None
    }
    relationships = await mine_inferred_relationships(
        builder, tables, declared=[], row_estimates=row_estimates
    )
    return [
        relationship_subject(
            r.child_table, r.child_columns, r.parent_table, r.parent_columns
        )
        for r in relationships
    ]


async def _amain(connection_id: str, tenant_id: str, ground_truth_path: Path, label: str) -> int:
    settings = get_settings()
    master_key = settings.secrets_master_key.get_secret_value()
    secrets = LocalFileSecretsStore(settings.secrets_file, master_key)
    session_factory: async_sessionmaker[AsyncSession] = get_session_factory()

    ground_truth_text = await asyncio.to_thread(ground_truth_path.read_text)
    ground_truth = json.loads(ground_truth_text)
    expected = ground_truth.get("relationship", [])

    with tenant_context(tenant_id):
        async with session_factory() as session:
            predicted = await infer_relationships_blind(session, secrets, settings, connection_id)

    metric = precision_recall_f1(predicted, expected)

    # Precision is resampled over the predicted population (each predicted item is "correct" or
    # not); recall is resampled over the expected population (each expected item was "found" or
    # not) - the standard way these two differ, per the plan's bootstrap-CI requirement.
    expected_set = set(expected)
    predicted_set = set(predicted)
    precision_labels = [1.0 if p in expected_set else 0.0 for p in predicted]
    recall_labels = [1.0 if e in predicted_set else 0.0 for e in expected]
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    precision_ci = bootstrap_ci(precision_labels, statistic=mean) if precision_labels else None
    recall_ci = bootstrap_ci(recall_labels, statistic=mean) if recall_labels else None

    report = {
        "workstream": "WS2",
        "connection_id": connection_id,
        "ground_truth": str(ground_truth_path),
        "expected_count": len(expected),
        "predicted_count": len(predicted),
        "predicted": sorted(predicted),
        "missed": sorted(set(expected) - set(predicted)),
        "false_positives": sorted(set(predicted) - set(expected)),
        "metric": metric.model_dump(),
        "precision_ci_95": precision_ci.model_dump() if precision_ci else None,
        "recall_ci_95": recall_ci.model_dump() if recall_ci else None,
    }
    def _write_report() -> Path:
        out_dir = Path("tests/evals/reports")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"ws2-relationships-{label}.json"
        out_path.write_text(json.dumps(report, indent=2))
        return out_path

    out_path = await asyncio.to_thread(_write_report)
    print(json.dumps(report, indent=2))
    print(f"wrote {out_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="WS2 baseline: relationship recall, no LLM")
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--ground-truth", type=Path, required=True)
    parser.add_argument("--label", default="baseline")
    args = parser.parse_args()
    return asyncio.run(_amain(args.connection_id, args.tenant_id, args.ground_truth, args.label))


if __name__ == "__main__":
    raise SystemExit(main())
