"""The evaluation harness (SPEC-008 R13): runs the analyzer's deterministic pipeline (schema
snapshot, profiling, relationships, rule mining - no model calls needed for any of this, so the
fake LLM only needs to exist, not be exercised, to keep this test focused on what R13 actually
gates) against the `medium` Datapilot Store in a real Postgres (testcontainers), compares mined
rules with the generator's `ground_truth.json`, and asserts the gates:

- recall >= 0.8 on ground-truth rules 1-4 and 6-8
- zero decoys reported (`orders.currency`, `products.currency` never become a rule)
- rule 5 (`payments.amount` vs the order total) is reported `soft: true` with its violation count

A per-rule-type precision/recall report is written to `tests/evals/reports/rule_mining.json`
(AC2). Needs Docker (testcontainers).

WS4 Part A also wires `status_transition` shape (b) (single status column + `LAG`-derived
transitions, `core/analyzer/rules/miners.py`'s `detect_status_transition_lag_candidates`) into the
same pipeline, so its real rule count on the Store is measured (see
`status_transition_shape_b_rules_found` in the written report), not assumed.

WS4 Part B (`test_rule_ranking_signal_comparison`) reuses the same mined rules to run a
deterministic ranking-signal comparison (`tools/kb_eval/rule_ranking.py`), written to
`tests/evals/reports/rule_ranking_signals.json`.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
from testcontainers.community.postgres import PostgresContainer

from core.analyzer import profiling
from core.analyzer import relationships as relationships_mod
from core.analyzer.queries import BoundedQueryBuilder
from core.analyzer.rules import miners
from core.analyzer.rules.models import MinedRule
from core.common.settings import get_settings
from core.connectors.base import Limits, ResultSet, TableSnapshot
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.connectors.postgres.pool import PoolRegistry
from core.db_gateway.validator import validate_sql
from tests.conftest import DEFAULT_ENV
from tools.datapilot_store import generate as store
from tools.kb_eval.rule_ranking import RankedItem, compare_ranking_signals

ADMIN_USER = "dp_admin"
ADMIN_PASSWORD = "admin-pw"
DB_NAME = "datapilot_store_eval"
SEED = 1
SCALE: store.Scale = "medium"

GATED_RULE_IDS = (1, 2, 3, "4a", "4b", 6, 7, 8)
MIN_RECALL = 0.8


@pytest.fixture(scope="module")
def postgres_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        "postgres:16-alpine", username=ADMIN_USER, password=ADMIN_PASSWORD, dbname=DB_NAME
    )
    container.start()
    try:
        yield container
    finally:
        container.stop()


def _host_port(container: PostgresContainer) -> tuple[str, int]:
    return container.get_container_host_ip(), int(container.get_exposed_port(5432))


def _parse_copy_blocks(data_sql: str) -> list[tuple[str, list[str]]]:
    """Parses `tools/datapilot_store/generate.py`'s `COPY <table> (<cols>) FROM STDIN; ... \\.`
    blocks into `(header, rows)` pairs, ready for `psycopg`'s native COPY protocol."""
    blocks = []
    lines = data_sql.splitlines()
    i = 0
    header_re = re.compile(r"^COPY (\S+) \(([^)]*)\) FROM STDIN;$")
    while i < len(lines):
        match = header_re.match(lines[i])
        if match is None:
            i += 1
            continue
        header = f"COPY {match.group(1)} ({match.group(2)}) FROM STDIN"
        rows = []
        i += 1
        while lines[i] != "\\.":
            rows.append(lines[i])
            i += 1
        blocks.append((header, rows))
        i += 1
    return blocks


async def _load_store(container: PostgresContainer) -> None:
    files = store.build_files(SEED, SCALE)
    host, port = _host_port(container)
    conn = await psycopg.AsyncConnection.connect(
        host=host, port=port, dbname=DB_NAME, user=ADMIN_USER, password=ADMIN_PASSWORD
    )
    async with conn.cursor() as cur:
        await cur.execute("CREATE ROLE dp_reader LOGIN PASSWORD 'reader-pw'")
        for statement in files["schema.sql"].split(";\n\n"):
            if statement.strip():
                await cur.execute(statement)
        for header, rows in _parse_copy_blocks(files["data.sql"]):
            async with cur.copy(header) as copy:
                for row in rows:
                    await copy.write(row + "\n")
        await cur.execute("GRANT USAGE ON SCHEMA public TO dp_reader")
        await cur.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO dp_reader")
        await cur.execute("ANALYZE")
    await conn.commit()
    await conn.close()


@pytest.fixture(scope="module")
def store_ready(postgres_container: PostgresContainer) -> PostgresContainer:
    asyncio.run(_load_store(postgres_container))
    return postgres_container


@pytest.fixture
def db_env(
    store_ready: PostgresContainer, monkeypatch: pytest.MonkeyPatch
) -> Iterator[PostgresContainer]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("APP_ENV", "test")
    get_settings.cache_clear()
    yield store_ready
    get_settings.cache_clear()


@pytest.fixture
async def registry() -> AsyncIterator[PoolRegistry]:
    reg = PoolRegistry()
    yield reg
    await reg.close_all()


class _Executor:
    """A `core.analyzer.queries.QueryExecutor` wired directly to a `PostgresConnector` (test-only;
    production code uses `ctx.db`/`EngineDbContext` instead, see `core/analyzer/nodes.py`)."""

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


def _semantic_type_hints(profile: profiling.TableProfile) -> dict[str, str]:
    hints = {name: "money" for name in profile.candidate_money_columns}
    for column in profile.columns:
        if column.name.lower() == "quantity":
            hints[column.name] = "quantity"
    return hints


async def _mine_table_rules(
    builder: BoundedQueryBuilder, table: TableSnapshot, profile: profiling.TableProfile
) -> list[MinedRule]:
    from core.analyzer.nodes import _mine_single_column_rules  # the exact logic kb_rules uses

    return await _mine_single_column_rules(builder, table, profile, _semantic_type_hints(profile))


async def _run_analyzer(
    container: PostgresContainer, registry: PoolRegistry
) -> tuple[list[MinedRule], dict[str, profiling.TableProfile]]:
    host, port = _host_port(container)
    config = PostgresConnectionConfig(
        connection_id="conn_eval",
        host=host,
        port=port,
        dbname=DB_NAME,
        ssl_mode="disable",
        read_user="dp_reader",
        read_password="reader-pw",
    )
    connector = PostgresConnector(config, registry=registry)
    snapshot = await connector.introspect()
    settings = get_settings()
    executor = _Executor(connector, snapshot.allowed_tables)
    builder = BoundedQueryBuilder(executor=executor, settings=settings)

    profiles: dict[str, profiling.TableProfile] = {}
    for table in snapshot.tables:
        profile = await profiling.profile_table(
            builder, table, estimated_rows=table.estimated_row_count or 0, max_rows=10_000
        )
        profiles[table.qualified_name] = profile

    declared = relationships_mod.declared_relationships(list(snapshot.tables))
    row_estimates = {t.qualified_name: (t.estimated_row_count or 0) for t in snapshot.tables}
    inferred = await relationships_mod.mine_inferred_relationships(
        builder, list(snapshot.tables), declared, row_estimates=row_estimates
    )
    all_relationships = declared + inferred

    all_rules: list[MinedRule] = []
    for table in snapshot.tables:
        profile = profiles[table.qualified_name]
        all_rules.extend(await _mine_table_rules(builder, table, profile))

    for st_candidate in miners.detect_status_transition_candidates(list(snapshot.tables), profiles):
        history_profile = profiles.get(st_candidate.history_table)
        if history_profile is None:
            continue
        plan = builder.plan(
            st_candidate.history_table, estimated_rows=history_profile.estimated_rows
        )
        result = await builder.run(miners.build_status_transition_query(plan, st_candidate))
        rule = miners.evaluate_status_transition(st_candidate, result)
        if rule is not None:
            all_rules.append(rule)

    # WS4 Part A: status_transition shape (b), single status column + LAG-derived transitions.
    # The Datapilot Store has no shape-(b)-eligible table today (every status column it generates
    # has a dedicated from/to history table - see the handoff note) so this is expected to find
    # nothing on the Store; it is wired in so the real count is measured, not assumed.
    for lag_candidate in miners.detect_status_transition_lag_candidates(
        list(snapshot.tables), profiles
    ):
        history_profile = profiles.get(lag_candidate.history_table)
        if history_profile is None:
            continue
        plan = builder.plan(
            lag_candidate.history_table, estimated_rows=history_profile.estimated_rows
        )
        result = await builder.run(miners.build_status_transition_lag_query(plan, lag_candidate))
        rule = miners.evaluate_status_transition_lag(lag_candidate, result)
        if rule is not None:
            all_rules.append(rule)

    for cross_candidate in miners.candidates_cross_table_comparison(
        list(snapshot.tables), all_relationships, profiles
    ):
        left_profile = profiles.get(cross_candidate.left_table)
        if left_profile is None:
            continue
        plan = builder.plan(cross_candidate.left_table, estimated_rows=left_profile.estimated_rows)
        result = await builder.run(miners.build_column_comparison_query(plan, cross_candidate))
        rule = miners.evaluate_column_comparison(cross_candidate, result)
        if rule is not None:
            all_rules.append(rule)

    return all_rules, profiles


def _matches(gt_rule: dict[str, Any], mined: MinedRule) -> bool:
    if mined.type != gt_rule["type"]:
        return False
    if not mined.table.endswith(gt_rule["table"]):
        return False
    gt_columns = set(gt_rule["columns"])
    return gt_columns.issubset(set(mined.columns)) or set(mined.columns).issubset(gt_columns)


def _score(ground_truth: dict[str, Any], mined_rules: list[MinedRule]) -> dict[str, Any]:
    by_type: dict[str, dict[str, Any]] = {}
    for gt_rule in ground_truth["rules"]:
        rule_type = gt_rule["type"]
        bucket = by_type.setdefault(rule_type, {"gt_total": 0, "gt_found": 0, "rule_ids": []})
        bucket["gt_total"] += 1
        found = any(_matches(gt_rule, m) for m in mined_rules)
        if found:
            bucket["gt_found"] += 1
        bucket["rule_ids"].append((gt_rule["id"], found))

    report = {
        "seed": SEED,
        "scale": SCALE,
        "per_type": {
            rule_type: {
                "recall": bucket["gt_found"] / bucket["gt_total"] if bucket["gt_total"] else None,
                "rules": bucket["rule_ids"],
            }
            for rule_type, bucket in by_type.items()
        },
        "mined_rule_count": len(mined_rules),
        # WS4 Part A: how many status_transition rules came from shape (b) (LAG-derived, a
        # "status_column" key in params.history) vs shape (a) (an explicit from/to pair).
        "status_transition_shape_b_rules_found": sum(
            1
            for m in mined_rules
            if m.type == "status_transition" and m.params.get("history", {}).get("status_column")
        ),
    }
    return report


async def test_rule_mining_precision_recall(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    ground_truth = store.generate(seed=SEED, scale=SCALE).ground_truth
    mined_rules, _profiles = await _run_analyzer(db_env, registry)

    report = _score(ground_truth, mined_rules)
    report_path = Path("tests/evals/reports/rule_mining.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )

    # Gate 1: recall >= 0.8 on rules 1-4 and 6-8.
    gated_ids = {str(i) for i in GATED_RULE_IDS}
    found_by_id = {
        str(rule_id): found
        for bucket in report["per_type"].values()
        for rule_id, found in bucket["rules"]
    }
    missing = [rid for rid in gated_ids if not found_by_id.get(rid, False)]
    found_count = len(gated_ids) - len(missing)
    assert found_count / len(gated_ids) >= MIN_RECALL, f"missing gated rules: {missing}"

    # Gate 2: zero decoys reported.
    for decoy in ground_truth["decoys"]:
        table, _, column = decoy.partition(".")
        for rule in mined_rules:
            assert not (rule.table.endswith(table) and column in rule.columns), (
                f"decoy {decoy} was reported as a rule: {rule}"
            )

    # Gate 3: rule 5 (payments.amount vs order total) is soft with its violation evidence.
    rule5_mined = [
        r
        for r in mined_rules
        if r.type == "column_comparison" and r.table.endswith("payments") and "amount" in r.columns
    ]
    assert rule5_mined, "rule 5 (payments.amount vs order total) was not reported at all"
    assert any(r.soft and r.evidence.violations > 0 for r in rule5_mined), (
        "rule 5 must be soft with its violation evidence, never a hard rule"
    )


def _ranked_items(
    ground_truth: dict[str, Any],
    mined_rules: list[MinedRule],
    profiles: dict[str, profiling.TableProfile],
) -> list[RankedItem]:
    items = []
    for i, rule in enumerate(mined_rules):
        table_profile = profiles.get(rule.table)
        estimated_rows = table_profile.estimated_rows if table_profile else 0
        coverage = (rule.evidence.support / estimated_rows) if estimated_rows else 0.0
        matches = any(_matches(gt, rule) for gt in ground_truth["rules"])
        items.append(
            RankedItem(
                key=f"{rule.type}:{rule.table}:{','.join(rule.columns)}#{i}",
                support=float(rule.evidence.support),
                succinctness=1.0 / len(rule.columns) if rule.columns else 0.0,
                coverage=coverage,
                violation_rate=rule.evidence.violation_rate,
                matches_ground_truth=matches,
            )
        )
    return items


async def test_rule_ranking_signal_comparison(
    db_env: PostgresContainer, registry: PoolRegistry
) -> None:
    """WS4 Part B: for each of support/succinctness/coverage/violation-rate, does sorting the
    Store's mined rules by that signal alone put the ground-truth-matching rules ahead of the
    rest? A deterministic, code-only comparison - explicitly NOT a claim about what a human
    reviewer would prefer (that needs the owner's own 100-rule labeled sample, out of scope here,
    see `docs/research/handoff/WS4.md`)."""
    ground_truth = store.generate(seed=SEED, scale=SCALE).ground_truth
    mined_rules, profiles = await _run_analyzer(db_env, registry)

    items = _ranked_items(ground_truth, mined_rules, profiles)
    rankings = compare_ranking_signals(items)

    report = {
        "seed": SEED,
        "scale": SCALE,
        "n_mined_rules": len(mined_rules),
        "n_ground_truth_matches": sum(1 for item in items if item.matches_ground_truth),
        "rankings": [r.model_dump() for r in rankings],
    }
    report_path = Path("tests/evals/reports/rule_ranking_signals.json")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(  # noqa: ASYNC240 (one-time report write, nothing else is running)
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )

    # A floor, not the comparison verdict: at least one signal should put a ground-truth match
    # within the top 20 given the Store's ground-truth rules all have real support. Which signal
    # orders best is read off the written report (per CLAUDE.md's "never invent numbers"), not
    # asserted here.
    assert any(r.first_match_rank is not None and r.first_match_rank <= 20 for r in rankings)


async def test_generator_is_deterministic_for_the_eval_seed() -> None:
    """A fast, no-Docker companion check: the exact seed/scale this eval uses is itself
    deterministic (R13's own precondition, R12 AC13)."""
    a = store.build_files(SEED, SCALE)
    b = store.build_files(SEED, SCALE)
    assert a == b
