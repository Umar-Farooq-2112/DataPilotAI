"""`kb_relationships` (SPEC-008 R6): declared foreign keys (confidence 1.0) plus inferred ones from
naming patterns and type compatibility, verified by a bounded overlap query. No model calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from core.analyzer.queries import (
    BoundedQueryBuilder,
    BuiltQuery,
    TableSamplingPlan,
    raw_query,
    select_from,
)
from core.connectors.base import (
    QueryTooExpensive,
    ResultSet,
    TableSnapshot,
    quote_qualified_name,
)
from core.engine.errors import PolicyBlocked

MIN_CHILD_SUPPORT = 100
MIN_OVERLAP = 0.99


class RelationshipEvidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    overlap: float
    support: int
    query_hash: str
    checked_at: datetime
    approximate: bool = False


class Relationship(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str  # "declared" | "inferred"
    child_table: str
    child_columns: list[str]
    parent_table: str
    parent_columns: list[str]
    confidence: float
    evidence: RelationshipEvidence | None = None


def declared_relationships(tables: list[TableSnapshot]) -> list[Relationship]:
    now = datetime.now(UTC)
    results = []
    for table in tables:
        for fk in table.foreign_keys:
            results.append(
                Relationship(
                    source="declared",
                    child_table=table.qualified_name,
                    child_columns=list(fk.columns),
                    parent_table=f"{fk.referenced_schema}.{fk.referenced_table}",
                    parent_columns=list(fk.referenced_columns),
                    confidence=1.0,
                    evidence=RelationshipEvidence(
                        overlap=1.0, support=0, query_hash="declared", checked_at=now
                    ),
                )
            )
    return results


@dataclass(frozen=True)
class InferredCandidate:
    child_table: str
    child_column: str
    parent_table: str
    parent_column: str


def _types_compatible(child_type: str, parent_type: str) -> bool:
    def _family(t: str) -> str:
        lowered = t.lower()
        if "int" in lowered or "serial" in lowered:
            return "int"
        if "uuid" in lowered:
            return "uuid"
        if "char" in lowered or "text" in lowered:
            return "text"
        return lowered

    return _family(child_type) == _family(parent_type)


#: Tables of these kinds can participate in inferred-relationship candidate generation, as either
#: the child or the parent side; a view's columns are not constraint-bearing (SPEC-021 R1 - a
#: Pagila baseline run found `actor_info`, a view, wrongly proposed as a FK-bearing child).
_RELATIONSHIP_CAPABLE_KINDS = frozenset({"table", "partitioned_table"})


def candidates_inferred(
    tables: list[TableSnapshot], declared: list[Relationship]
) -> list[InferredCandidate]:
    """Candidate column pairs by naming pattern (R6, extended by SPEC-021 R2): `<table>_id`,
    `<table>_<pk>`, the same name as the other table's primary key column, or a column name
    *ending* with one of those patterns (e.g. `original_language_id` matches `language`'s
    `language_id` pattern) - a suffix match is only kept when it is unambiguous (exactly one
    parent table matches); excludes pairs already declared and excludes views/materialized views
    from both sides (SPEC-021 R1)."""
    declared_pairs = {
        (r.child_table, tuple(r.child_columns), r.parent_table) for r in declared
    }
    relationship_capable = [t for t in tables if t.kind in _RELATIONSHIP_CAPABLE_KINDS]
    candidates: list[InferredCandidate] = []
    for child in relationship_capable:
        for column in child.columns:
            name = column.name.lower()
            exact_matches: list[tuple[TableSnapshot, str]] = []
            suffix_matches: list[tuple[TableSnapshot, str]] = []
            for parent in relationship_capable:
                if parent.qualified_name == child.qualified_name:
                    continue
                if parent.primary_key is None or len(parent.primary_key.columns) != 1:
                    continue
                parent_pk = parent.primary_key.columns[0]
                singular = parent.name.lower().rstrip("s")
                patterns = {
                    f"{parent.name.lower()}_id",
                    f"{singular}_id",
                    f"{parent.name.lower()}_{parent_pk.lower()}",
                }
                if name in patterns or (name == parent_pk.lower() and name != "id"):
                    exact_matches.append((parent, parent_pk))
                elif any(name.endswith(f"_{p}") for p in patterns):
                    suffix_matches.append((parent, parent_pk))

            matched_parents = list(exact_matches)
            if len(suffix_matches) == 1:
                matched_parents.append(suffix_matches[0])
            # len(suffix_matches) > 1: ambiguous suffix match against more than one parent table
            # in the same schema - skipped, not guessed (SPEC-021 R2).

            for parent, parent_pk in matched_parents:
                parent_column = next((c for c in parent.columns if c.name == parent_pk), None)
                if parent_column is None or not _types_compatible(
                    column.data_type, parent_column.data_type
                ):
                    continue
                key = (child.qualified_name, (column.name,), parent.qualified_name)
                if key in declared_pairs:
                    continue
                candidates.append(
                    InferredCandidate(
                        child_table=child.qualified_name,
                        child_column=column.name,
                        parent_table=parent.qualified_name,
                        parent_column=parent_pk,
                    )
                )
    return candidates


def build_overlap_query(
    child_plan: TableSamplingPlan, candidate: InferredCandidate
) -> BuiltQuery:
    child_quoted = f'"{candidate.child_column}"'
    parent_table = quote_qualified_name(candidate.parent_table)
    parent_quoted = f'"{candidate.parent_column}"'
    # `aliased_source_sql` puts the alias *before* TABLESAMPLE, the only order Postgres (and the
    # validator's parser) accepts - a real bug found end to end: the previous version appended the
    # alias after `source_sql`'s own TABLESAMPLE clause, which is invalid SQL, latent until a
    # table large enough to need sampling went through this query (never exercised before this
    # session's row-estimate fix in tools/kb_eval/relationship_eval.py).
    sql = (
        f"SELECT count(*) FILTER (WHERE EXISTS (SELECT 1 FROM {parent_table} p "
        f"WHERE p.{parent_quoted} = c.{child_quoted})) AS matched, count(*) AS support "
        f"FROM {child_plan.aliased_source_sql('c')} WHERE c.{child_quoted} IS NOT NULL"
    )
    return raw_query(sql, approximate=child_plan.approximate)


def build_parent_uniqueness_query(
    parent_plan: TableSamplingPlan, parent_column: str
) -> BuiltQuery:
    quoted = f'"{parent_column}"'
    return select_from(
        parent_plan,
        f"count(DISTINCT {quoted}) AS distinct_count, count(*) AS total",
        where=f"{quoted} IS NOT NULL",
    )


def evaluate_inferred(
    candidate: InferredCandidate,
    *,
    overlap_result: ResultSet,
    parent_unique_result: ResultSet,
    approximate: bool,
    query_hash: str,
) -> Relationship | None:
    overlap_row = _row_dict(overlap_result)
    support = int(overlap_row.get("support") or 0)
    matched = int(overlap_row.get("matched") or 0)
    overlap = matched / support if support else 0.0
    # SPEC-021 R3: a below-floor table (e.g. a tiny reference table like `staff`/`store`) is no
    # longer auto-rejected when its overlap is a perfect 1.0 - the floor was never shown to add
    # protection beyond overlap + parent-uniqueness in that case, and caused real false
    # negatives. Below-floor support with imperfect overlap is still rejected exactly as before.
    if support < MIN_CHILD_SUPPORT and overlap < 1.0:
        return None
    if overlap < MIN_OVERLAP:
        return None

    parent_row = _row_dict(parent_unique_result)
    parent_total = int(parent_row.get("total") or 0)
    parent_distinct = int(parent_row.get("distinct_count") or 0)
    if parent_total == 0 or parent_distinct != parent_total:
        return None  # parent column must be unique on the sample

    confidence = overlap * min(1.0, support / 1000)
    return Relationship(
        source="inferred",
        child_table=candidate.child_table,
        child_columns=[candidate.child_column],
        parent_table=candidate.parent_table,
        parent_columns=[candidate.parent_column],
        confidence=confidence,
        evidence=RelationshipEvidence(
            overlap=overlap,
            support=support,
            query_hash=query_hash,
            checked_at=datetime.now(UTC),
            approximate=approximate,
        ),
    )


def _row_dict(result: ResultSet) -> dict[str, Any]:
    names = [c.name for c in result.columns]
    if not result.rows:
        return {}
    return dict(zip(names, result.rows[0], strict=True))


async def mine_inferred_relationships(
    builder: BoundedQueryBuilder,
    tables: list[TableSnapshot],
    declared: list[Relationship],
    *,
    row_estimates: dict[str, int],
) -> list[Relationship]:
    import hashlib

    results: list[Relationship] = []
    for candidate in candidates_inferred(tables, declared):
        child_rows = row_estimates.get(candidate.child_table, 0)
        parent_rows = row_estimates.get(candidate.parent_table, 0)
        child_plan = builder.plan(candidate.child_table, estimated_rows=child_rows)
        parent_plan = builder.plan(candidate.parent_table, estimated_rows=parent_rows)
        overlap_query = build_overlap_query(child_plan, candidate)
        parent_query = build_parent_uniqueness_query(parent_plan, candidate.parent_column)
        try:
            overlap_result = await builder.run(overlap_query, max_rows=1)
            parent_result = await builder.run(parent_query, max_rows=1)
        except (QueryTooExpensive, PolicyBlocked) as exc:
            # A real bug found end to end against a large database (airlines): without a row
            # estimate on both sides, a candidate pair's overlap check can cost more than the
            # gateway's plan-cost cap allows. Fail closed on *this candidate only* (don't suggest
            # an unverified relationship) rather than crashing the whole relationships step - an
            # unrelated candidate pair that's cheap to verify shouldn't be lost because one pair
            # wasn't. In production `ctx.db.run_select` always wraps `QueryTooExpensive` as
            # `PolicyBlocked(code="query_too_expensive")` before it ever reaches here (found live
            # against AdventureWorks: this except clause never fired because it only matched the
            # unwrapped connector exception) - re-raise any other `PolicyBlocked` reason (e.g. a
            # rejected SQL string) instead of silently swallowing a real validator bug.
            if isinstance(exc, PolicyBlocked) and exc.code != "query_too_expensive":
                raise
            continue
        query_hash = hashlib.sha256(overlap_query.sql.encode("utf-8")).hexdigest()
        relationship = evaluate_inferred(
            candidate,
            overlap_result=overlap_result,
            parent_unique_result=parent_result,
            approximate=child_plan.approximate or parent_plan.approximate,
            query_hash=query_hash,
        )
        if relationship is not None:
            results.append(relationship)
    return results


__all__ = [
    "MIN_CHILD_SUPPORT",
    "MIN_OVERLAP",
    "RelationshipEvidence",
    "Relationship",
    "declared_relationships",
    "InferredCandidate",
    "candidates_inferred",
    "build_overlap_query",
    "build_parent_uniqueness_query",
    "evaluate_inferred",
    "mine_inferred_relationships",
]
