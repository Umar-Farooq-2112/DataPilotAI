"""The `kb_*` internal nodes (SPEC-008 R1): `kb_snapshot` -> `for_each(kb_profile_table)` ->
(done) `kb_meanings` -> `kb_relationships` -> `kb_rules` -> `kb_trends` -> `kb_persist`.

Every node is `internal=True` (SPEC-007 R14): excluded from `GET /v1/nodes` and rejected in
user-authored workflows, only ever reachable through `core/analyzer/workflow.py`'s
code-built definition. Every node reads database rows only through `ctx.db` (never
`core.db_gateway`/`core.connectors` directly) and calls a model only through `ctx.llm` - the hard
rule in `CLAUDE.md` applies to this module exactly as it does to `core/blocks`.
"""

from __future__ import annotations

import builtins
from typing import Any

from pydantic import BaseModel, ConfigDict

from core.analyzer import meanings, persist, relationships, trends
from core.analyzer.profiling import TableProfile, profile_table
from core.analyzer.queries import BoundedQueryBuilder
from core.analyzer.relationships import Relationship
from core.analyzer.rules import miners
from core.analyzer.rules.explain import explain_rule
from core.analyzer.rules.models import MinedRule
from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import register_node
from core.common.db import session_scope
from core.common.settings import get_settings
from core.connectors.base import TableSnapshot
from core.engine.errors import NonRetryableError

# ---- kb_snapshot --------------------------------------------------------------------------


class KbSnapshotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbSnapshotOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    snapshot_id: str
    content_hash: str
    tables: list[dict[str, Any]]


NODE_SPEC_SNAPSHOT = register_node(
    NodeSpec(
        type="kb_snapshot",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: schema snapshot",
        description="Takes (or reuses) a schema snapshot of the connection (R1/R9).",
        side_effects="reads_database",
        config_model=KbSnapshotConfig,
        output_model=KbSnapshotOutput,
        example={},
        internal=True,
    )
)


class KbSnapshotBlock:
    type = "kb_snapshot"
    version = 1
    config_schema: builtins.type[BaseModel] = KbSnapshotConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        snapshot_id, content_hash, snapshot = await ctx.db.get_schema_snapshot()
        tables = [t.model_dump(mode="json") for t in snapshot.tables]
        output = KbSnapshotOutput(snapshot_id=snapshot_id, content_hash=content_hash, tables=tables)
        return StepResult(output=output.model_dump())


_snapshot_block: Block = KbSnapshotBlock()

# ---- kb_profile_table (for_each body) ---------------------------------------------------------


class KbProfileTableConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbProfileTableOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table: dict[str, Any]
    profile: dict[str, Any]


NODE_SPEC_PROFILE_TABLE = register_node(
    NodeSpec(
        type="kb_profile_table",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: profile one table",
        description="Per-column statistics for one table, no model calls (R3).",
        side_effects="reads_database",
        config_model=KbProfileTableConfig,
        output_model=KbProfileTableOutput,
        example={},
        internal=True,
    )
)


class KbProfileTableBlock:
    type = "kb_profile_table"
    version = 1
    config_schema: builtins.type[BaseModel] = KbProfileTableConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        item = inputs["profile_loop"]["item"]
        table = TableSnapshot.model_validate(item)
        settings = get_settings()
        builder = BoundedQueryBuilder(executor=ctx.db, settings=settings)
        profile = await profile_table(
            builder,
            table,
            estimated_rows=table.estimated_row_count or 0,
            max_rows=settings.analyzer_sample_rows,
        )
        output = KbProfileTableOutput(table=item, profile=profile.model_dump(mode="json"))
        return StepResult(output=output.model_dump())


_profile_table_block: Block = KbProfileTableBlock()


# ---- shared helpers to rebuild typed objects from ancestor context (dicts) -----------------


def _tables_from_snapshot(inputs: dict[str, Any]) -> list[TableSnapshot]:
    tables = inputs.get("snapshot", {}).get("tables", [])
    return [TableSnapshot.model_validate(t) for t in tables]


def _profiles_from_loop(inputs: dict[str, Any]) -> dict[str, TableProfile]:
    results = inputs.get("profile_loop", {}).get("results", [])
    return {
        r["table"]["schema_name"] + "." + r["table"]["name"]: TableProfile.model_validate(
            r["profile"]
        )
        for r in results
    }


def _semantic_types_from_meanings(inputs: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for entry in inputs.get("meanings", {}).get("meanings", []):
        for col in entry.get("column_meanings", []):
            out[col["name"]] = col["semantic_type"]
    return out


# ---- kb_meanings ----------------------------------------------------------------------------


class KbMeaningsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbMeaningsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meanings: list[dict[str, Any]]
    # A table whose meanings call never produced valid output within the repair budget (an LLM is
    # not perfectly reliable, especially on a wide table) is reported here - by name and reason -
    # rather than failing the entire analysis for every other table that succeeded (R5).
    failed: list[dict[str, str]] = []


NODE_SPEC_MEANINGS = register_node(
    NodeSpec(
        type="kb_meanings",
        kind="block",
        version=1,
        category="ai",
        display_name="Knowledge map: table and column meanings",
        description="One model call per table, producing plain-English meanings (R5).",
        side_effects="calls_model",
        config_model=KbMeaningsConfig,
        output_model=KbMeaningsOutput,
        example={},
        internal=True,
    )
)


class KbMeaningsBlock:
    type = "kb_meanings"
    version = 1
    config_schema: builtins.type[BaseModel] = KbMeaningsConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        sample_policy = ctx.run.trigger_payload.get("sample_policy", "masked_pii")
        results = inputs.get("profile_loop", {}).get("results", [])
        out: list[dict[str, Any]] = []
        failed: list[dict[str, str]] = []
        for item in results:
            table = TableSnapshot.model_validate(item["table"])
            profile = TableProfile.model_validate(item["profile"])
            try:
                table_meaning, column_meanings = await meanings.infer_table_meanings(
                    ctx.llm, table, profile, sample_policy=sample_policy
                )
            except NonRetryableError as exc:
                # A transient (`RetryableError`) failure is left to propagate: the engine's own
                # step-retry already handles that correctly. This is specifically for an LLM that
                # never produced valid output within its repair budget (R5) - one wide/hard table
                # shouldn't fail the whole connection's analysis when every other table succeeded.
                failed.append({"table": table.qualified_name, "error": str(exc)})
                continue
            out.append(
                {
                    "table": table.qualified_name,
                    "table_meaning": table_meaning.model_dump(mode="json"),
                    "column_meanings": [c.model_dump(mode="json") for c in column_meanings],
                }
            )
        return StepResult(output=KbMeaningsOutput(meanings=out, failed=failed).model_dump())


_meanings_block: Block = KbMeaningsBlock()


# ---- kb_relationships -----------------------------------------------------------------------


class KbRelationshipsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbRelationshipsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    relationships: list[dict[str, Any]]


NODE_SPEC_RELATIONSHIPS = register_node(
    NodeSpec(
        type="kb_relationships",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: relationships",
        description="Declared foreign keys plus inferred relationships (R6).",
        side_effects="reads_database",
        config_model=KbRelationshipsConfig,
        output_model=KbRelationshipsOutput,
        example={},
        internal=True,
    )
)


class KbRelationshipsBlock:
    type = "kb_relationships"
    version = 1
    config_schema: builtins.type[BaseModel] = KbRelationshipsConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        tables = _tables_from_snapshot(inputs)
        declared = relationships.declared_relationships(tables)
        settings = get_settings()
        builder = BoundedQueryBuilder(executor=ctx.db, settings=settings)
        row_estimates = {t.qualified_name: (t.estimated_row_count or 0) for t in tables}
        inferred = await relationships.mine_inferred_relationships(
            builder, tables, declared, row_estimates=row_estimates
        )
        all_relationships = declared + inferred
        output = KbRelationshipsOutput(
            relationships=[r.model_dump(mode="json") for r in all_relationships]
        )
        return StepResult(output=output.model_dump())


_relationships_block: Block = KbRelationshipsBlock()


# ---- kb_rules --------------------------------------------------------------------------------


class KbRulesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbRulesOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rules: list[dict[str, Any]]


NODE_SPEC_RULES = register_node(
    NodeSpec(
        type="kb_rules",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: rule mining",
        description="Six deterministic rule miners plus a one-sentence explanation (R7).",
        side_effects="calls_model",
        config_model=KbRulesConfig,
        output_model=KbRulesOutput,
        example={},
        internal=True,
    )
)


async def _with_sample_violations(rule: MinedRule, rows: list[dict[str, Any]]) -> MinedRule:
    """Attaches fetched (and already-masked) violating rows to a mined rule's evidence (R7
    row-level evidence) - a no-op when there's nothing to attach, so every call site can call this
    unconditionally rather than guarding on `violations > 0` itself."""
    if not rows:
        return rule
    evidence = rule.evidence.model_copy(update={"sample_violations": rows})
    return rule.model_copy(update={"evidence": evidence})


async def _mine_single_column_rules(
    builder: BoundedQueryBuilder,
    table: TableSnapshot,
    profile: TableProfile,
    semantic_types: dict[str, str],
) -> list[MinedRule]:
    found: list[MinedRule] = []
    plan = builder.plan(table.qualified_name, estimated_rows=profile.estimated_rows)
    pk_columns = list(table.primary_key.columns) if table.primary_key else []

    for av_candidate in miners.candidates_allowed_values(table, profile):
        half_a = await builder.run(
            miners.build_allowed_values_split_query(plan, av_candidate.column, 0)
        )
        half_b = await builder.run(
            miners.build_allowed_values_split_query(plan, av_candidate.column, 1)
        )
        rule = miners.evaluate_allowed_values(av_candidate, half_a=half_a, half_b=half_b)
        if rule is not None:
            found.append(rule)

    for range_candidate in miners.candidates_range(profile, semantic_types):
        result = await builder.run(miners.build_range_check_query(plan, range_candidate))
        rule = miners.evaluate_range(range_candidate, result)
        if rule is not None and rule.evidence.violations > 0:
            rows = await miners.fetch_range_violations(
                builder, plan, range_candidate, pk_columns=pk_columns
            )
            rule = await _with_sample_violations(rule, rows)
        if rule is not None:
            found.append(rule)

    for unique_candidate in miners.candidates_unique(table, profile):
        result = await builder.run(miners.build_unique_check_query(plan, unique_candidate))
        rule = miners.evaluate_unique(unique_candidate, result, approximate=plan.approximate)
        if rule is not None:
            found.append(rule)

    for not_null_candidate in miners.candidates_not_null(profile):
        result = await builder.run(miners.build_not_null_check_query(plan, not_null_candidate))
        rule = miners.evaluate_not_null(not_null_candidate, result)
        if rule is not None:
            found.append(rule)

    for comparison_candidate in miners.candidates_same_table_comparison(table, profile):
        result = await builder.run(miners.build_column_comparison_query(plan, comparison_candidate))
        rule = miners.evaluate_column_comparison(comparison_candidate, result)
        if rule is not None and rule.evidence.violations > 0:
            rows = await miners.fetch_column_comparison_violations(
                builder, plan, comparison_candidate, pk_columns=pk_columns
            )
            rule = await _with_sample_violations(rule, rows)
        if rule is not None:
            found.append(rule)

    return found


class KbRulesBlock:
    type = "kb_rules"
    version = 1
    config_schema: builtins.type[BaseModel] = KbRulesConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        tables = _tables_from_snapshot(inputs)
        profiles_by_table = _profiles_from_loop(inputs)
        semantic_types = _semantic_types_from_meanings(inputs)
        relationship_dicts = inputs.get("relationships", {}).get("relationships", [])
        parsed_relationships = [Relationship.model_validate(r) for r in relationship_dicts]

        settings = get_settings()
        builder = BoundedQueryBuilder(executor=ctx.db, settings=settings)

        all_rules: list[MinedRule] = []
        for table in tables:
            profile = profiles_by_table.get(table.qualified_name)
            if profile is None:
                continue
            all_rules.extend(
                await _mine_single_column_rules(builder, table, profile, semantic_types)
            )

        status_transition_candidates = miners.detect_status_transition_candidates(
            tables, profiles_by_table
        )
        for st_candidate in status_transition_candidates:
            history_profile = profiles_by_table.get(st_candidate.history_table)
            if history_profile is None:
                continue
            plan = builder.plan(
                st_candidate.history_table, estimated_rows=history_profile.estimated_rows
            )
            result = await builder.run(miners.build_status_transition_query(plan, st_candidate))
            rule = miners.evaluate_status_transition(st_candidate, result)
            if rule is not None:
                all_rules.append(rule)

        lag_candidates = miners.detect_status_transition_lag_candidates(tables, profiles_by_table)
        for lag_candidate in lag_candidates:
            history_profile = profiles_by_table.get(lag_candidate.history_table)
            if history_profile is None:
                continue
            plan = builder.plan(
                lag_candidate.history_table, estimated_rows=history_profile.estimated_rows
            )
            result = await builder.run(
                miners.build_status_transition_lag_query(plan, lag_candidate)
            )
            rule = miners.evaluate_status_transition_lag(lag_candidate, result)
            if rule is not None:
                all_rules.append(rule)

        tables_by_name = {t.qualified_name: t for t in tables}
        cross_table_candidates = miners.candidates_cross_table_comparison(
            tables, parsed_relationships, profiles_by_table
        )
        for cross_candidate in cross_table_candidates:
            left_profile = profiles_by_table.get(cross_candidate.left_table)
            if left_profile is None:
                continue
            plan = builder.plan(
                cross_candidate.left_table, estimated_rows=left_profile.estimated_rows
            )
            result = await builder.run(miners.build_column_comparison_query(plan, cross_candidate))
            rule = miners.evaluate_column_comparison(cross_candidate, result)
            if rule is not None and rule.evidence.violations > 0:
                left_table = tables_by_name.get(cross_candidate.left_table)
                left_pk = (
                    list(left_table.primary_key.columns)
                    if left_table and left_table.primary_key
                    else []
                )
                rows = await miners.fetch_column_comparison_violations(
                    builder, plan, cross_candidate, pk_columns=left_pk
                )
                rule = await _with_sample_violations(rule, rows)
            if rule is not None:
                all_rules.append(rule)

        explained = await _explain_rules_tolerantly(ctx.llm, all_rules)
        output = KbRulesOutput(rules=[r.model_dump(mode="json") for r in explained])
        return StepResult(output=output.model_dump())


async def _explain_rules_tolerantly(llm: Any, rules: list[MinedRule]) -> list[MinedRule]:
    """Explains every rule, but an LLM is not perfectly reliable: a rule whose one-sentence
    explanation never produces valid output within the repair budget keeps the rule itself
    (still correct, still mined deterministically) with `explanation: None`, rather than failing
    the whole connection's analysis over one unexplained rule (R7)."""
    explained: list[MinedRule] = []
    for rule in rules:
        try:
            explained.append(await explain_rule(llm, rule))
        except NonRetryableError:
            explained.append(rule)
    return explained


_rules_block: Block = KbRulesBlock()


# ---- kb_trends -------------------------------------------------------------------------------


class KbTrendsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbTrendsOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trends: list[dict[str, Any]]


NODE_SPEC_TRENDS = register_node(
    NodeSpec(
        type="kb_trends",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: trends",
        description="Counts over time, top values and growth, no model calls (R8).",
        side_effects="reads_database",
        config_model=KbTrendsConfig,
        output_model=KbTrendsOutput,
        example={},
        internal=True,
    )
)


class KbTrendsBlock:
    type = "kb_trends"
    version = 1
    config_schema: builtins.type[BaseModel] = KbTrendsConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        tables = _tables_from_snapshot(inputs)
        profiles_by_table = _profiles_from_loop(inputs)
        settings = get_settings()
        builder = BoundedQueryBuilder(executor=ctx.db, settings=settings)

        results: list[dict[str, Any]] = []
        for table in tables:
            profile = profiles_by_table.get(table.qualified_name)
            if profile is None:
                continue
            if profile.estimated_rows < trends.MIN_TABLE_ROWS:
                continue
            if profile.candidate_timestamp_column is None:
                continue
            money_column = (
                profile.candidate_money_columns[0] if profile.candidate_money_columns else None
            )
            categorical_columns = [
                c.name
                for c in profile.columns
                if c.name in profile.candidate_status_columns
                and 1 < c.distinct_count <= trends.MAX_CATEGORICAL_DISTINCT
            ]
            result = await trends.compute_trends(
                builder,
                table=table.qualified_name,
                timestamp_column=profile.candidate_timestamp_column,
                estimated_rows=profile.estimated_rows,
                money_column=money_column,
                categorical_columns=categorical_columns,
            )
            results.append(result.model_dump(mode="json"))

        return StepResult(output=KbTrendsOutput(trends=results).model_dump())


_trends_block: Block = KbTrendsBlock()


# ---- kb_persist ------------------------------------------------------------------------------


class KbPersistConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class KbPersistOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    counts: dict[str, int]


NODE_SPEC_PERSIST = register_node(
    NodeSpec(
        type="kb_persist",
        kind="block",
        version=1,
        category="data",
        display_name="Knowledge map: persist",
        description="Writes this analysis's knowledge_items with carry-over from the previous "
        "analysis (R9).",
        side_effects="writes_database",
        config_model=KbPersistConfig,
        output_model=KbPersistOutput,
        example={},
        internal=True,
    )
)


def _build_candidates(inputs: dict[str, Any]) -> list[persist.CandidateItem]:
    candidates: list[persist.CandidateItem] = []

    for entry in inputs.get("meanings", {}).get("meanings", []):
        table = entry["table"]
        table_meaning = entry["table_meaning"]
        candidates.append(
            persist.CandidateItem(
                kind="table_meaning",
                subject=persist.table_meaning_subject(table),
                title=f"Table: {table}",
                body={"description": table_meaning["description"], "role": table_meaning["role"]},
                evidence={"source": "llm"},
                confidence=table_meaning["confidence"],
            )
        )
        for col in entry.get("column_meanings", []):
            candidates.append(
                persist.CandidateItem(
                    kind="column_meaning",
                    subject=persist.column_meaning_subject(table, col["name"]),
                    title=f"{table}.{col['name']}",
                    body={
                        "description": col["description"],
                        "semantic_type": col["semantic_type"],
                        "pii": col["pii"],
                    },
                    evidence={"source": "llm"},
                    confidence=col["confidence"],
                )
            )

    for rel in inputs.get("relationships", {}).get("relationships", []):
        candidates.append(
            persist.CandidateItem(
                kind="relationship",
                subject=persist.relationship_subject(
                    rel["child_table"],
                    rel["child_columns"],
                    rel["parent_table"],
                    rel["parent_columns"],
                ),
                title=f"{rel['child_table']} -> {rel['parent_table']}",
                body={
                    "source": rel["source"],
                    "child_columns": rel["child_columns"],
                    "parent_columns": rel["parent_columns"],
                },
                evidence=rel.get("evidence") or {},
                confidence=rel["confidence"],
            )
        )

    for rule in inputs.get("rules", {}).get("rules", []):
        candidates.append(
            persist.CandidateItem(
                kind="rule",
                subject=persist.rule_subject(
                    rule["table"], rule["type"], rule["columns"], rule["params"]
                ),
                title=rule.get("explanation") or f"{rule['type']} on {rule['table']}",
                body={
                    "type": rule["type"],
                    "table": rule["table"],
                    "columns": rule["columns"],
                    "params": rule["params"],
                    "soft": rule["soft"],
                },
                evidence=rule["evidence"],
                confidence=rule["confidence"],
                violation_rate=rule["evidence"]["violation_rate"],
                support=rule["evidence"]["support"],
            )
        )

    for trend in inputs.get("trends", {}).get("trends", []):
        candidates.append(
            persist.CandidateItem(
                kind="trend",
                subject=persist.trend_subject(trend["table"]),
                title=f"Trend: {trend['table']}",
                body={"timestamp_column": trend["timestamp_column"]},
                evidence={"approximate": trend["approximate"]},
                confidence=1.0,
            )
        )

    return candidates


class KbPersistBlock:
    type = "kb_persist"
    version = 1
    config_schema: builtins.type[BaseModel] = KbPersistConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        connection_id = ctx.run.trigger_payload.get("connection_id")
        snapshot_id = inputs.get("snapshot", {}).get("snapshot_id")
        assert isinstance(connection_id, str)
        assert isinstance(snapshot_id, str)
        candidates = _build_candidates(inputs)
        summary_markdown = persist.render_summary_markdown(inputs)

        async def _write() -> dict[str, Any]:
            async with session_scope() as session:
                counts = await persist.persist_knowledge_map(
                    session,
                    connection_id=connection_id,
                    snapshot_id=snapshot_id,
                    candidates=candidates,
                    summary_markdown=summary_markdown,
                )
                await session.commit()
                return counts

        counts = await ctx.side_effect("kb_persist", ctx.run.run_id, _write)
        return StepResult(output=KbPersistOutput(counts=counts).model_dump())


_persist_block: Block = KbPersistBlock()


__all__ = [
    "KbSnapshotBlock",
    "KbProfileTableBlock",
    "KbMeaningsBlock",
    "KbRelationshipsBlock",
    "KbRulesBlock",
    "KbTrendsBlock",
    "KbPersistBlock",
]
