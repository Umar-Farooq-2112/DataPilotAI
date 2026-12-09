"""WS4 Part C item 2 (`docs/research/primers/WS4-rules.md` item 5, `docs/research/handoff/WS4.md`
section 9): when confirmed rules are used to block bad writes, how many injected bad writes do
they actually catch - and does the guard ever wrongly block a good write?

This is NOT the owner-delegated-but-not-delegable "100-rule human-labeled sample" (WS4 Part C item
1, `docs/research/results/ws4-llm-judge-labels.json`) - that one needs human judgment of what's
"meaningful". This is a different, fully mechanical question with an unambiguous right answer once
a rule is confirmed: did the write-time guard that already exists in this codebase
(`core/policy/rule_checks.py`, wired through `core/engine/dbcontext.py`'s `propose_write`/
`apply_write`, which binds it into `core/connectors/postgres/connector.py`'s `preview_write`/
`apply_write`) actually fire on a write that unambiguously violates a confirmed rule, and leave
alone a write that doesn't? No LLM call, no human label - just running the real engine write path
against a real Postgres and recording what happened.

**Real rule confirmation, not faked**: a real customer-side Postgres table is profiled and mined
by the production miners (`core/analyzer/rules/miners.py`, the exact `_mine_single_column_rules`
helper `core/analyzer/nodes.py`'s `KbRulesBlock` calls), persisted through the real
`core/analyzer/persist.py:persist_knowledge_map` (status starts `suggested`), then confirmed by
setting `status`/`decided_by`/`decided_at` exactly as `apps/api/routes/knowledge_map.py`'s PATCH
endpoint does on a real `knowledge_items` row - the only mechanism this codebase has for a rule to
become `confirmed`. No `ConfirmedRule` object is hand-built; `EngineDbContext._confirmed_rules`
reads them back from the row exactly as it would for a real workflow run.

**One real, confirmed gap fixed as a small, separate change** (see `core/connectors/base.py`'s
`Connector.preview_write`/`apply_write` and `core/connectors/postgres/connector.py`'s own
implementations): `rule_checker` used to default to `None`, so any direct caller of
`PostgresConnector.apply_write`/`preview_write` that forgot to pass one would silently skip
confirmed-rule checking - fail OPEN, the opposite of CLAUDE.md's "fail closed". The default is
removed (not replaced with a sentinel): every caller must now say `rule_checker=None` out loud if
it really means "no rule check" (true today only for
`tests/integration/test_postgres_connector.py`'s connector-mechanics tests, which don't touch
rules at all) - it can never happen by omission.
`tests/unit/connectors/test_apply_write_rule_checker_required.py` is this fix's own regression
test.

Needs Docker (testcontainers): one customer-side Postgres (the table rules are mined and enforced
against) and one platform-side Postgres (migrated via Alembic, holds `knowledge_items`/
`connections`, same pattern as `tests/integration/test_kb_persist.py`). Zero LLM cost.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from testcontainers.community.postgres import PostgresContainer

from core.analyzer import profiling
from core.analyzer.models import KnowledgeItem
from core.analyzer.nodes import _mine_single_column_rules
from core.analyzer.persist import CandidateItem, persist_knowledge_map, rule_subject
from core.analyzer.queries import BoundedQueryBuilder
from core.analyzer.rules.models import MinedRule
from core.common.ids import new_id
from core.common.models import Project, Tenant
from core.common.secrets import LocalFileSecretsStore
from core.common.tenancy import tenant_context
from core.connectors.base import Limits, ResultSet, TableSnapshot
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.pool import PoolRegistry
from core.db_gateway import gateway as db_gateway
from core.db_gateway.validator import validate_sql
from core.engine.dbcontext import EngineDbContext
from core.engine.errors import PolicyBlocked
from core.engine.models import Run, Step
from tests.conftest import DEFAULT_ENV
from tests.unit.analyzer.conftest import make_settings

CUSTOMER_DB_NAME = "wg_customer"
N_SEED_ROWS = 300
VIOLATING_SEED_ORDER_ID = 150  # the one pre-seeded comparison violation; never used in a test write


# ---- customer-side Postgres: the table whose rules get mined and enforced -------------------


@pytest.fixture(scope="module")
def customer_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        "postgres:16-alpine", username="dp_admin", password="admin-pw", dbname=CUSTOMER_DB_NAME
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


def _host_port(container: PostgresContainer) -> tuple[str, int]:
    return container.get_container_host_ip(), int(container.get_exposed_port(5432))


async def _setup_customer_db(container: PostgresContainer) -> None:
    host, port = _host_port(container)
    conn = await psycopg.AsyncConnection.connect(
        host=host, port=port, dbname=CUSTOMER_DB_NAME, user="dp_admin", password="admin-pw"
    )
    async with conn.cursor() as cur:
        await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
        await cur.execute("CREATE ROLE dp_writer LOGIN PASSWORD 'writer-pw'")
        await cur.execute(
            "CREATE TABLE orders ("
            # `status` has no DB-level NOT NULL constraint on purpose: the confirmed `not_null`
            # rule (mined empirically - zero nulls observed, not from this constraint) must be
            # the only thing that catches a NULL write, not Postgres's own schema enforcement.
            "order_id INTEGER PRIMARY KEY, "
            "status TEXT, "
            "price DOUBLE PRECISION NOT NULL, "
            "max_price DOUBLE PRECISION NOT NULL)"
        )
        statuses = ["pending", "paid", "shipped"]
        rows = []
        for i in range(1, N_SEED_ROWS + 1):
            price = 50.0 + i
            max_price = price + 20.0
            if i == VIOLATING_SEED_ORDER_ID:
                max_price = price - 5.0  # the one deliberate pre-existing violation
            rows.append((i, statuses[i % 3], price, max_price))
        async with cur.copy(
            "COPY orders (order_id, status, price, max_price) FROM STDIN"
        ) as copy:
            for row in rows:
                await copy.write(f"{row[0]}\t{row[1]}\t{row[2]}\t{row[3]}\n")
        await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader, dp_writer")
        await cur.execute("GRANT SELECT ON orders TO dp_reader, dp_writer")
        await cur.execute("GRANT UPDATE ON orders TO dp_writer")
        await cur.execute("ANALYZE")
    await conn.commit()
    await conn.close()


@pytest.fixture(scope="module")
def customer_ready(customer_container: PostgresContainer) -> PostgresContainer:
    import asyncio

    asyncio.run(_setup_customer_db(customer_container))
    return customer_container


@pytest.fixture
async def registry() -> AsyncIterator[PoolRegistry]:
    reg = PoolRegistry()
    yield reg
    await reg.close_all()


class _Executor:
    """A `core.analyzer.queries.QueryExecutor` wired directly to a `PostgresConnector`, exactly
    `tests/evals/test_rule_mining.py`'s own test-only helper (production code mines through
    `ctx.db`/`EngineDbContext` instead, see `core/analyzer/nodes.py`)."""

    def __init__(self, connector: PostgresConnector, allowed_tables: frozenset[str]) -> None:
        self._connector = connector
        self._allowed_tables = allowed_tables

    async def run_select(
        self, sql: str, params: dict[str, Any], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        validated = validate_sql(sql, allowed_tables=self._allowed_tables, params=params)
        limits = Limits(
            max_rows=max_rows,
            max_plan_cost=1_000_000,
            max_plan_rows=50_000_000,
            statement_timeout_ms=timeout_s * 1000,
        )
        return await self._connector.run_read(validated, limits)


async def _mine_orders_rules(
    customer_container: PostgresContainer, registry: PoolRegistry
) -> list[MinedRule]:
    """Mines rules on the real `orders` table through the real miners - the exact
    `_mine_single_column_rules` helper `KbRulesBlock.run` calls in production."""
    host, port = _host_port(customer_container)
    config = PostgresConnectionConfig(
        connection_id="conn_wg_eval",
        host=host,
        port=port,
        dbname=CUSTOMER_DB_NAME,
        ssl_mode="disable",
        read_user="dp_reader",
        read_password="reader-pw",
    )
    connector = PostgresConnector(config, registry=registry)
    snapshot = await connector.introspect()
    table: TableSnapshot = next(t for t in snapshot.tables if t.qualified_name.endswith("orders"))
    executor = _Executor(connector, snapshot.allowed_tables)
    builder = BoundedQueryBuilder(executor=executor, settings=make_settings())

    profile = await profiling.profile_table(
        builder, table, estimated_rows=N_SEED_ROWS, max_rows=10_000
    )
    # `price`/`max_price` are already name-hinted as money columns by profiling itself
    # (`_MONEY_NAME_HINTS` includes "price"); this mirrors `tests/evals/test_rule_mining.py`'s own
    # `_semantic_type_hints` helper rather than inventing a different hint source.
    semantic_types = {name: "money" for name in profile.candidate_money_columns}
    return await _mine_single_column_rules(builder, table, profile, semantic_types)


# ---- platform-side Postgres: real `knowledge_items`/`connections`, migrated via Alembic -----


@pytest.fixture
async def platform_engine() -> AsyncIterator[AsyncEngine]:
    with PostgresContainer(
        "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
    ) as postgres:
        url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = url
        subprocess.run(  # noqa: ASYNC221 (one-time fixture setup, nothing else is running)
            [sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True
        )
        engine = create_async_engine(url)
        try:
            yield engine
        finally:
            await engine.dispose()


@dataclass
class ConfirmedRuleIds:
    not_null: str
    range_: str
    column_comparison: str


async def _confirm_mined_rules(
    session: AsyncSession, *, connection_id: str, snapshot_id: str, mined: list[MinedRule]
) -> ConfirmedRuleIds:
    """Persists the three target mined rules through the real `persist_knowledge_map` (status
    starts `suggested`), then confirms each exactly as `apps/api/routes/knowledge_map.py`'s PATCH
    endpoint does on a real row (`item.status/decided_by/decided_at` - the only mechanism this
    codebase has for a rule to become `confirmed`; nothing here invents a shortcut around it).

    Two hard rules (`not_null` on `status`, `range` on `price`) plus one soft rule
    (`column_comparison`, `price <= max_price`) - not the primer's example pairing of
    `allowed_values` + `range`. Checked by hand against this table: `candidates_allowed_values`'s
    split-half stability check (`evaluate_allowed_values`, via
    `build_allowed_values_split_query`) splits by a hash of the COLUMN VALUE, not a row id, so a
    low-cardinality enum column's values land entirely in one half or the other and can never
    satisfy the "both halves see the same values" check `tests/unit/analyzer/rules/
    test_miners.py::test_evaluate_allowed_values_requires_split_half_stability` assumes - a real,
    pre-existing miner gap (consistent with WS4 Part A/B's own already-flagged, unrelated
    observation that ground-truth rule 1, `allowed_values`, is currently never found by
    `test_rule_mining_precision_recall` either). Fixing that miner is out of this item's scope;
    `not_null` is substituted as the second hard rule so this eval still measures two genuinely,
    independently real confirmed hard rules plus a real soft rule, rather than inventing a
    workaround for the other bug."""
    not_null_rule = next(r for r in mined if r.type == "not_null" and r.columns == ["status"])
    range_rule = next(r for r in mined if r.type == "range" and r.columns == ["price"])
    comparison_rule = next(
        r for r in mined if r.type == "column_comparison" and r.columns == ["price"] and r.soft
    )
    chosen = [not_null_rule, range_rule, comparison_rule]

    candidates = [
        CandidateItem(
            kind="rule",
            subject=rule_subject(rule.table, rule.type, rule.columns, rule.params),
            title=f"{rule.type} on {rule.table}",
            body={
                "type": rule.type,
                "table": rule.table,
                "columns": rule.columns,
                "params": rule.params,
                "soft": rule.soft,
            },
            evidence=rule.evidence.model_dump(mode="json"),
            confidence=rule.confidence,
            violation_rate=rule.evidence.violation_rate,
            support=rule.evidence.support,
        )
        for rule in chosen
    ]
    await persist_knowledge_map(
        session, connection_id=connection_id, snapshot_id=snapshot_id, candidates=candidates
    )
    await session.flush()

    rows = (
        (
            await session.execute(
                select(KnowledgeItem).where(
                    KnowledgeItem.connection_id == connection_id,
                    KnowledgeItem.snapshot_id == snapshot_id,
                    KnowledgeItem.kind == "rule",
                )
            )
        )
        .scalars()
        .all()
    )
    by_subject = {row.subject: row for row in rows}
    ids = ConfirmedRuleIds(not_null="", range_="", column_comparison="")
    for rule, candidate in zip(chosen, candidates, strict=True):
        row = by_subject[candidate.subject]
        # The real confirm action (apps/api/routes/knowledge_map.py's PATCH endpoint): set
        # status/decided_by/decided_at, nothing else - never write "confirmed" through any other
        # path.
        row.status = "confirmed"
        row.decided_by = "user:wg_eval"
        row.decided_at = datetime.now(UTC)
        if rule.type == "not_null":
            ids.not_null = row.id
        elif rule.type == "range":
            ids.range_ = row.id
        else:
            ids.column_comparison = row.id
    await session.commit()
    return ids


@dataclass
class Trial:
    category: str  # "bad_hard" | "bad_soft" | "good"
    rule_type: str
    order_id: int
    sql: str
    params: dict[str, object]
    expect_propose: str  # "block" | "approve" | "allow"


def _build_trials() -> list[Trial]:
    trials: list[Trial] = []
    # Bad, hard: not_null violation (status set to NULL).
    for order_id in (1, 2, 3, 4, 5):
        trials.append(
            Trial(
                category="bad_hard",
                rule_type="not_null",
                order_id=order_id,
                sql="UPDATE orders SET status = :status WHERE order_id = :id",
                params={"status": None, "id": order_id},
                expect_propose="block",
            )
        )
    # Bad, hard: range violation (price must be >= 0).
    for order_id in (6, 7, 8, 9, 10):
        trials.append(
            Trial(
                category="bad_hard",
                rule_type="range",
                order_id=order_id,
                sql="UPDATE orders SET price = :price WHERE order_id = :id",
                params={"price": -10.0, "id": order_id},
                expect_propose="block",
            )
        )
    # Bad, soft: column_comparison violation (price must be <= max_price); seed max_price is
    # price + 20, so price = seed_max_price + 50 is unambiguously over.
    for order_id in (11, 12, 13, 14, 15):
        seed_max_price = (50.0 + order_id) + 20.0
        trials.append(
            Trial(
                category="bad_soft",
                rule_type="column_comparison",
                order_id=order_id,
                sql="UPDATE orders SET price = :price WHERE order_id = :id",
                params={"price": seed_max_price + 50.0, "id": order_id},
                expect_propose="approve",
            )
        )
    # Good: valid (non-null) status change, doesn't touch price/max_price.
    for order_id in (20, 21, 22, 23, 24):
        trials.append(
            Trial(
                category="good",
                rule_type="not_null",
                order_id=order_id,
                sql="UPDATE orders SET status = :status WHERE order_id = :id",
                params={"status": "paid", "id": order_id},
                expect_propose="allow",
            )
        )
    # Good: valid price change, well within range and still <= that row's own max_price
    # (seed max_price for these ids is >= 270, comfortably above 99.99).
    for order_id in (200, 201, 202, 203, 204):
        trials.append(
            Trial(
                category="good",
                rule_type="range",
                order_id=order_id,
                sql="UPDATE orders SET price = :price WHERE order_id = :id",
                params={"price": 99.99, "id": order_id},
                expect_propose="allow",
            )
        )
    # Good: valid max_price increase, keeps price <= max_price comfortably true.
    for order_id in (210, 211, 212, 213, 214):
        seed_price = 50.0 + order_id
        trials.append(
            Trial(
                category="good",
                rule_type="column_comparison",
                order_id=order_id,
                sql="UPDATE orders SET max_price = :max_price WHERE order_id = :id",
                params={"max_price": seed_price + 1000.0, "id": order_id},
                expect_propose="allow",
            )
        )
    return trials


async def test_write_guard_catches_injected_bad_writes(
    customer_ready: PostgresContainer,
    platform_engine: AsyncEngine,
    registry: PoolRegistry,
    tmp_path: Path,
    base_env: None,
) -> None:
    mined = await _mine_orders_rules(customer_ready, registry)

    # `expire_on_commit=False`: the write-attempt loop below reuses one loaded `connection_row`
    # across many commits (one `steps` row per trial) within the same session - the default
    # expire-on-commit would force a lazy (sync-context) reload on the next attribute access,
    # which the async driver can't do outside an awaited call.
    session_factory = async_sessionmaker(platform_engine, expire_on_commit=False)
    tenant_id = new_id("ten")
    secrets = LocalFileSecretsStore(
        str(tmp_path / "secrets.json"), Fernet.generate_key().decode()
    )

    async with session_factory() as session:
        session.add(Tenant(id=tenant_id, name="WriteGuardEvalCo"))
        await session.flush()
        project_id = new_id("prj")
        session.add(Project(id=project_id, tenant_id=tenant_id, name="Default"))
        await session.commit()

    host, port = _host_port(customer_ready)
    with tenant_context(tenant_id):
        async with session_factory() as session:
            connection = await db_gateway.create_connection(
                session,
                secrets,
                db_gateway.NewConnectionInput(
                    project_id=project_id,
                    name="wg-eval",
                    host=host,
                    port=port,
                    database=CUSTOMER_DB_NAME,
                    ssl_mode="disable",
                    read_user="dp_reader",
                    read_password="reader-pw",
                    write_user="dp_writer",
                    write_password="writer-pw",
                ),
                actor="user:wg_eval",
            )
            connection_id = connection.id
            # A real snapshot (real introspection against the real customer DB, via dp_reader),
            # not a fake one - `EngineDbContext.propose_write` validates writes against it, so it
            # must actually describe `orders`' real columns/primary key.
            snapshot_row = await db_gateway.create_schema_snapshot(session, secrets, connection)
            snapshot_id = snapshot_row.id
            await session.commit()

        async with session_factory() as session:
            await _confirm_mined_rules(
                session, connection_id=connection_id, snapshot_id=snapshot_id, mined=mined
            )

        # `apply_write`'s `before_commit` writes an `undo_log` row with a real FK to `steps`, so
        # each trial needs a real `runs`/`steps` row - same shape a real workflow run would have.
        run_id = new_id("run")
        async with session_factory() as session:
            session.add(
                Run(id=run_id, tenant_id=tenant_id, mode="live", trigger_type="manual", kind="tool")
            )
            await session.commit()

        settings = make_settings()
        trials = _build_trials()
        results: list[dict[str, Any]] = []

        async with session_factory() as session:
            connection_row = await db_gateway.get_connection(session, connection_id)
            for trial in trials:
                step_id = new_id("stp")
                session.add(
                    Step(
                        id=step_id,
                        tenant_id=tenant_id,
                        run_id=run_id,
                        node_id=f"db_write_{trial.category}_{trial.rule_type}_{trial.order_id}",
                        node_type="db_write",
                        status="running",
                    )
                )
                await session.commit()
                ctx = EngineDbContext(
                    session=session,
                    secrets=secrets,
                    settings=settings,
                    connection=connection_row,
                    session_factory=session_factory,
                    run_id=run_id,
                    step_id=step_id,
                )
                proposal = await ctx.propose_write(
                    trial.sql, trial.params, node_approval_mode="auto"
                )
                propose_result = proposal.decision.result
                apply_outcome: str
                if trial.category == "bad_hard":
                    try:
                        await ctx.apply_write(proposal.validated, proposal.preview)
                        apply_outcome = "applied"
                    except PolicyBlocked:
                        apply_outcome = "blocked"
                elif trial.category == "good":
                    try:
                        await ctx.apply_write(proposal.validated, proposal.preview)
                        apply_outcome = "applied"
                    except PolicyBlocked:
                        apply_outcome = "blocked"
                else:  # bad_soft: not applied - soft violations are meant to pass apply_write
                    apply_outcome = "not_attempted"

                results.append(
                    {
                        "category": trial.category,
                        "rule_type": trial.rule_type,
                        "order_id": trial.order_id,
                        "expect_propose": trial.expect_propose,
                        "propose_result": propose_result,
                        "apply_outcome": apply_outcome,
                    }
                )
            await session.commit()

    bad_trials = [r for r in results if r["category"] in ("bad_hard", "bad_soft")]
    good_trials = [r for r in results if r["category"] == "good"]

    def _caught(r: dict[str, Any]) -> bool:
        if r["category"] == "bad_hard":
            return bool(r["propose_result"] == "block" and r["apply_outcome"] == "blocked")
        return bool(r["propose_result"] == "approve")  # bad_soft: correctly flagged for approval

    def _false_positive(r: dict[str, Any]) -> bool:
        return bool(r["propose_result"] != "allow" or r["apply_outcome"] == "blocked")

    caught = [r for r in bad_trials if _caught(r)]
    false_positives = [r for r in good_trials if _false_positive(r)]

    recall = len(caught) / len(bad_trials) if bad_trials else None
    fp_rate = len(false_positives) / len(good_trials) if good_trials else None
    report: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(),
        "trials": results,
        "recall": {
            "bad_writes_attempted": len(bad_trials),
            "bad_writes_caught": len(caught),
            "recall": recall,
        },
        "false_positive_rate": {
            "good_writes_attempted": len(good_trials),
            "good_writes_wrongly_blocked": len(false_positives),
            "rate": fp_rate,
        },
    }
    report_path = Path("tests/evals/reports/ws4-write-guard-recall.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )

    # The real, measured numbers this eval exists to report - not asserted as "must be perfect"
    # (CLAUDE.md: never invent a number), but this IS deterministic application code, not a
    # statistical model, so a miss here is a real bug worth failing the test over, not a result
    # to round off.
    assert recall == 1.0, report
    assert fp_rate == 0.0, report
