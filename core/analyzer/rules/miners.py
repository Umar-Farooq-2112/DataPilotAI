"""The six rule miners (SPEC-008 R7). Each miner splits into a pure `candidates_*` function (reads
only the table's profile/schema, no I/O), a pure `build_*_query` function (R2's
`BoundedQueryBuilder`), and a pure `evaluate_*` function that turns a check's `ResultSet` into a
`MinedRule` or `None` when it fails its thresholds. `mine_*` ties these together against a live
`BoundedQueryBuilder`. Keeping the decision logic pure means every threshold can be unit-tested
against a fabricated `ResultSet`, without a database.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from core.analyzer import masking
from core.analyzer.profiling import TableProfile, supports_equality
from core.analyzer.queries import BoundedQueryBuilder, TableSamplingPlan, raw_query, select_from
from core.analyzer.rules.models import MinedRule, RuleEvidence, confidence_from_evidence
from core.connectors.base import ResultSet, TableSnapshot, quote_qualified_name

if TYPE_CHECKING:
    from core.analyzer.relationships import Relationship

MIN_SUPPORT = 100
MAX_VIOLATION_RATE = 0.005  # 0.5%
MAX_SAMPLE_VIOLATIONS = 5

# ADR-015: a `unique` rule mined from a sampled (approximate) table is weak evidence - Bernoulli
# sampling can only ever fail to find a duplicate that's really there (WS1 measured a 100% miss
# rate across 30 trials at 10% sampling), never wrongly invent one. Still propose the rule (so a
# human sees it in the confirm/edit/reject workflow) but halve its confidence and mark it soft, so
# it's never treated as a full-scan-verified hard constraint without review.
UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY = 0.5

_MONEY_SEMANTIC_HINTS = ("money", "quantity", "percentage")
_FREE_TEXT_HINTS = ("notes", "description", "comment", "bio", "address")

# shortcut: evaluate_* functions report violation counts/rates but not the up-to-5 masked sample
# violating values R7 asks for in evidence.sample_violations; that needs each check query to also
# fetch a few offending rows, not just aggregate counts. Upgrade when R10's rule-detail UI needs
# to show sample violations (currently only the count is surfaced).


def _now() -> datetime:
    return datetime.now(UTC)


def _row_dicts(result: ResultSet) -> list[dict[str, Any]]:
    names = [c.name for c in result.columns]
    return [dict(zip(names, row, strict=True)) for row in result.rows]


def _mask_row(row: dict[str, Any]) -> dict[str, Any]:
    """Masks every value in a fetched row through the same code-level PII/secret guardrail as
    anything else that reaches a model prompt or the UI (R4 extension): a sample violating row is
    real customer data, and showing it as rule "evidence" must never be a way around masking."""
    masked: dict[str, Any] = {}
    for column_name, value in row.items():
        if value is None:
            masked[column_name] = None
            continue
        text = str(value)
        is_sensitive = masking.is_pii_like(column_name, [text])
        masked[column_name] = masking.mask_value(text) if is_sensitive else value
    return masked


async def _fetch_sample_violations(
    builder: BoundedQueryBuilder,
    plan: TableSamplingPlan,
    *,
    pk_columns: list[str],
    extra_columns: list[str],
    where: str,
    params: dict[str, Any] | None = None,
    limit: int = MAX_SAMPLE_VIOLATIONS,
) -> list[dict[str, Any]]:
    """Fetches up to `limit` violating rows (primary key plus the column(s) the rule is actually
    about) for a rule whose evidence reports `violations > 0` (R7's row-level evidence). Returns
    `[]` when the table has no primary key to anchor on - a sample row with no way to identify it
    isn't useful evidence and risks looking like a full unkeyed dump."""
    if not pk_columns:
        return []
    columns = list(dict.fromkeys([*pk_columns, *extra_columns]))
    select_list = ", ".join(f'"{c}"' for c in columns)
    query = select_from(plan, select_list, where=where, limit=limit, params=params)
    result = await builder.run(query)
    return [_mask_row(row) for row in _row_dicts(result)]


def _looks_like_id_or_free_text(column_name: str) -> bool:
    lowered = column_name.lower()
    if lowered in ("id",) or lowered.endswith("_id"):
        return True
    return any(hint in lowered for hint in _FREE_TEXT_HINTS)


# ---- allowed_values ------------------------------------------------------------------------


@dataclass(frozen=True)
class AllowedValuesCandidate:
    table: str
    column: str
    values: list[Any]
    support: int


def candidates_allowed_values(
    table: TableSnapshot, profile: TableProfile
) -> list[AllowedValuesCandidate]:
    candidates = []
    for column in profile.columns:
        if column.kind not in ("string", "numeric", "boolean"):
            continue
        if _looks_like_id_or_free_text(column.name):
            continue
        if column.distinct_count <= 1 or column.distinct_count > 20:
            continue
        total = sum(v.frequency for v in column.top_values)
        if total == 0:
            continue
        distinct_share = column.distinct_count / total if total else 1.0
        if distinct_share > 0.02:
            continue
        candidates.append(
            AllowedValuesCandidate(
                table=profile.table,
                column=column.name,
                values=[v.value for v in column.top_values],
                support=total,
            )
        )
    return candidates


def build_allowed_values_split_query(plan: TableSamplingPlan, column: str, half: int) -> Any:
    quoted = f'"{column}"'
    # A deterministic split: even/odd row hash, not random per-call (so the two halves are stable
    # across a retry of the same step).
    where = f"mod(abs(hashtext({quoted}::text)), 2) = {half}"
    return select_from(
        plan,
        f"{quoted} AS value, count(*) AS frequency",
        where=f"{quoted} IS NOT NULL AND {where}",
        group_by=quoted,
        order_by="frequency DESC",
        limit=20,
    )


def evaluate_allowed_values(
    candidate: AllowedValuesCandidate,
    *,
    half_a: ResultSet,
    half_b: ResultSet,
) -> MinedRule | None:
    if candidate.support < MIN_SUPPORT:
        return None
    values_a = {row["value"] for row in _row_dicts(half_a)}
    values_b = {row["value"] for row in _row_dicts(half_b)}
    total_a = sum(row["frequency"] for row in _row_dicts(half_a)) or 1
    total_b = sum(row["frequency"] for row in _row_dicts(half_b)) or 1
    major_a = {row["value"] for row in _row_dicts(half_a) if row["frequency"] / total_a >= 0.01}
    major_b = {row["value"] for row in _row_dicts(half_b) if row["frequency"] / total_b >= 0.01}
    if not major_a.issubset(values_b) or not major_b.issubset(values_a):
        return None  # fails split-half stability (R7)

    evidence = RuleEvidence(
        support=candidate.support,
        violations=0,
        violation_rate=0.0,
        checked_at=_now(),
    )
    return MinedRule(
        type="allowed_values",
        table=candidate.table,
        columns=[candidate.column],
        params={"values": candidate.values},
        soft=False,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


# ---- range ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class RangeCandidate:
    table: str
    column: str
    bound: float
    min_exclusive: bool
    also_cap_100: bool


def candidates_range(profile: TableProfile, semantic_types: dict[str, str]) -> list[RangeCandidate]:
    candidates = []
    for column in profile.columns:
        if column.kind != "numeric":
            continue
        semantic = semantic_types.get(column.name)
        if semantic not in _MONEY_SEMANTIC_HINTS:
            continue
        if column.min_value is None:
            continue
        min_value = float(column.min_value)
        if min_value >= 0:
            candidates.append(
                RangeCandidate(
                    table=profile.table,
                    column=column.name,
                    bound=0,
                    min_exclusive=min_value > 0,
                    also_cap_100=semantic == "percentage",
                )
            )
    return candidates


def build_range_check_query(plan: TableSamplingPlan, candidate: RangeCandidate) -> Any:
    quoted = f'"{candidate.column}"'
    op = "<=" if not candidate.min_exclusive else "<"
    where = f"{quoted} {op} {candidate.bound}"
    if candidate.also_cap_100:
        where = f"({where}) OR {quoted} > 100"
    return select_from(
        plan,
        f"count(*) FILTER (WHERE {where}) AS violations, count(*) AS support",
        where=f"{quoted} IS NOT NULL",
    )


def _range_violation_where(candidate: RangeCandidate) -> str:
    """The predicate `build_range_check_query` counts; shared with `fetch_range_violations` so the
    two can never drift apart (R7 row-level evidence)."""
    quoted = f'"{candidate.column}"'
    op = "<=" if not candidate.min_exclusive else "<"
    where = f"{quoted} {op} {candidate.bound}"
    if candidate.also_cap_100:
        where = f"({where}) OR {quoted} > 100"
    return where


async def fetch_range_violations(
    builder: BoundedQueryBuilder,
    plan: TableSamplingPlan,
    candidate: RangeCandidate,
    *,
    pk_columns: list[str],
) -> list[dict[str, Any]]:
    return await _fetch_sample_violations(
        builder,
        plan,
        pk_columns=pk_columns,
        extra_columns=[candidate.column],
        where=_range_violation_where(candidate),
    )


def evaluate_range(candidate: RangeCandidate, result: ResultSet) -> MinedRule | None:
    row = _row_dicts(result)[0] if result.rows else {"violations": 0, "support": 0}
    support = int(row.get("support") or 0)
    violations = int(row.get("violations") or 0)
    if support < MIN_SUPPORT:
        return None
    violation_rate = violations / support
    if violation_rate > MAX_VIOLATION_RATE:
        return None
    params: dict[str, Any] = {"min": candidate.bound, "min_exclusive": candidate.min_exclusive}
    if candidate.also_cap_100:
        params["max"] = 100
    evidence = RuleEvidence(
        support=support, violations=violations, violation_rate=violation_rate, checked_at=_now()
    )
    return MinedRule(
        type="range",
        table=candidate.table,
        columns=[candidate.column],
        params=params,
        soft=violations > 0,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


# ---- unique ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class UniqueCandidate:
    table: str
    columns: list[str]


def candidates_unique(table: TableSnapshot, profile: TableProfile) -> list[UniqueCandidate]:
    declared: set[frozenset[str]] = set()
    if table.primary_key is not None:
        declared.add(frozenset(table.primary_key.columns))
    for uc in table.unique_constraints:
        declared.add(frozenset(uc.columns))
    profiles_by_name = {c.name: c for c in profile.columns}
    candidates = []
    for column in table.columns:
        key = frozenset({column.name})
        if key in declared:
            continue
        col_profile = profiles_by_name.get(column.name)
        if col_profile is None or col_profile.kind == "boolean":
            continue
        # `xml` has no equality operator at all (can't be `DISTINCT`'d) - found live against
        # AdventureWorks's `JobCandidate.Resume`, which crashed the whole rules step instead of
        # just skipping this one uncheckable column.
        if not supports_equality(column.data_type):
            continue
        candidates.append(UniqueCandidate(table=profile.table, columns=[column.name]))
    return candidates


def build_unique_check_query(plan: TableSamplingPlan, candidate: UniqueCandidate) -> Any:
    quoted_cols = ", ".join(f'"{c}"' for c in candidate.columns)
    not_null = " AND ".join(f'"{c}" IS NOT NULL' for c in candidate.columns)
    return select_from(
        plan,
        f"count(*) AS total, count(DISTINCT ({quoted_cols})) AS distinct_count",
        where=not_null,
    )


def evaluate_unique(
    candidate: UniqueCandidate, result: ResultSet, *, approximate: bool = False
) -> MinedRule | None:
    """`approximate` is the sampling plan's own flag (`TableSamplingPlan.approximate` /
    `TableProfile.approximate`) for the table this check ran against. "No duplicate found" on a
    Bernoulli sample is weak evidence of uniqueness (ADR-015) - unlike `violations > 0`, which is
    conclusive either way, a sample that finds nothing wrong can still be hiding a real duplicate
    elsewhere in the table. The rule is still proposed (never silently dropped), but marked `soft`
    and `evidence.approximate=True` with a reduced confidence, so a human reviews it before it is
    ever treated as a full-scan-verified hard constraint."""
    row = _row_dicts(result)[0] if result.rows else {"total": 0, "distinct_count": 0}
    total = int(row.get("total") or 0)
    distinct = int(row.get("distinct_count") or 0)
    if total < MIN_SUPPORT:
        return None
    violations = max(0, total - distinct)
    if violations > 0:
        return None  # not unique on this sample: not suggested
    evidence = RuleEvidence(
        support=total, violations=0, violation_rate=0.0, checked_at=_now(), approximate=approximate
    )
    confidence = confidence_from_evidence(evidence)
    if approximate:
        confidence *= UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY
    return MinedRule(
        type="unique",
        table=candidate.table,
        columns=candidate.columns,
        params={"columns": candidate.columns},
        soft=approximate,
        evidence=evidence,
        confidence=confidence,
    )


# ---- not_null ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class NotNullCandidate:
    table: str
    column: str
    when_column: str | None = None
    when_value: Any = None


def candidates_not_null(profile: TableProfile) -> list[NotNullCandidate]:
    candidates: list[NotNullCandidate] = []
    categorical = [c for c in profile.columns if c.kind == "string" and 1 < c.distinct_count <= 20]
    for column in profile.columns:
        if column.null_rate == 0.0 and column.distinct_count > 0:
            candidates.append(NotNullCandidate(table=profile.table, column=column.name))
    for target in profile.columns:
        if target.null_rate == 0.0:
            continue
        for category in categorical:
            if category.name == target.name:
                continue
            for value in category.top_values:
                candidates.append(
                    NotNullCandidate(
                        table=profile.table,
                        column=target.name,
                        when_column=category.name,
                        when_value=value.value,
                    )
                )
    return candidates


def build_not_null_check_query(plan: TableSamplingPlan, candidate: NotNullCandidate) -> Any:
    quoted = f'"{candidate.column}"'
    if candidate.when_column is None:
        return select_from(
            plan, f"count(*) FILTER (WHERE {quoted} IS NULL) AS violations, count(*) AS support"
        )
    when_quoted = f'"{candidate.when_column}"'
    return select_from(
        plan,
        f"count(*) FILTER (WHERE {quoted} IS NULL) AS violations, count(*) AS support",
        where=f"{when_quoted} = :when_value",
        params={"when_value": candidate.when_value},
    )


def evaluate_not_null(candidate: NotNullCandidate, result: ResultSet) -> MinedRule | None:
    row = _row_dicts(result)[0] if result.rows else {"violations": 0, "support": 0}
    support = int(row.get("support") or 0)
    violations = int(row.get("violations") or 0)
    if support < MIN_SUPPORT or violations > 0:
        return None
    evidence = RuleEvidence(support=support, violations=0, violation_rate=0.0, checked_at=_now())
    params: dict[str, Any] = {}
    if candidate.when_column is not None:
        params = {"when": {"column": candidate.when_column, "in": [candidate.when_value]}}
    return MinedRule(
        type="not_null",
        table=candidate.table,
        columns=[candidate.column],
        params=params,
        soft=False,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


# ---- status_transition -----------------------------------------------------------------------


@dataclass(frozen=True)
class StatusTransitionCandidate:
    history_table: str
    entity_column: str
    time_column: str
    from_column: str
    to_column: str
    target_table: str
    target_column: str


_FROM_STATUS_HINTS = ("from_status", "old_status", "prev_status", "status_from")
_TO_STATUS_HINTS = ("to_status", "new_status", "status_to")


def detect_status_transition_candidates(
    tables: list[TableSnapshot], profiles_by_table: dict[str, TableProfile]
) -> list[StatusTransitionCandidate]:
    """Shape (a) (R7): a dedicated history/audit table with `from`/`to` status columns, a time
    column and a single-column foreign key to the entity table, whose own profile names a
    status-like column as the target. Shape (b) (a single status column, transitions derived with
    `LAG`) is `detect_status_transition_lag_candidates` below (WS4 Part A)."""
    candidates: list[StatusTransitionCandidate] = []
    for table in tables:
        name = table.name.lower()
        if "history" not in name and "log" not in name and "audit" not in name:
            continue
        cols = {c.name.lower(): c.name for c in table.columns}
        from_col = next((cols[k] for k in cols if k in _FROM_STATUS_HINTS), None)
        to_col = next((cols[k] for k in cols if k in _TO_STATUS_HINTS), None)
        if from_col is None or to_col is None:
            continue
        profile = profiles_by_table.get(table.qualified_name)
        time_col = profile.candidate_timestamp_column if profile else None
        entity_fk = next((fk for fk in table.foreign_keys if len(fk.columns) == 1), None)
        if time_col is None or entity_fk is None:
            continue
        target_table = f"{entity_fk.referenced_schema}.{entity_fk.referenced_table}"
        target_profile = profiles_by_table.get(target_table)
        if target_profile is None or not target_profile.candidate_status_columns:
            continue
        candidates.append(
            StatusTransitionCandidate(
                history_table=table.qualified_name,
                entity_column=entity_fk.columns[0],
                time_column=time_col,
                from_column=from_col,
                to_column=to_col,
                target_table=target_table,
                target_column=target_profile.candidate_status_columns[0],
            )
        )
    return candidates


@dataclass(frozen=True)
class StatusTransitionLagCandidate:
    """Shape (b) (WS4 Part A): a log/history/audit-named table that records a single status value
    per row (not an explicit from/to pair) alongside a timestamp and a single-column FK to its
    entity table. The data itself never states a transition directly, so one must be derived with
    `LAG(status) OVER (PARTITION BY entity_column ORDER BY time_column)` - the previous row's
    status for the same entity is the "from", the current row's is the "to"."""

    history_table: str
    entity_column: str
    time_column: str
    status_column: str
    target_table: str
    target_column: str


def detect_status_transition_lag_candidates(
    tables: list[TableSnapshot], profiles_by_table: dict[str, TableProfile]
) -> list[StatusTransitionLagCandidate]:
    """Mirrors `detect_status_transition_candidates`'s shape (a) loop exactly, but looks for ONE
    status-like column instead of a `from`/`to` pair. A table already matched by shape (a) (it
    declares both a from and a to column) is skipped here - shape (a)'s explicit pair is strictly
    better evidence than a `LAG`-derived guess over the same data."""
    candidates: list[StatusTransitionLagCandidate] = []
    for table in tables:
        name = table.name.lower()
        if "history" not in name and "log" not in name and "audit" not in name:
            continue
        cols = {c.name.lower(): c.name for c in table.columns}
        has_from = any(k in cols for k in _FROM_STATUS_HINTS)
        has_to = any(k in cols for k in _TO_STATUS_HINTS)
        if has_from and has_to:
            continue  # shape (a) already covers this table
        profile = profiles_by_table.get(table.qualified_name)
        if profile is None or not profile.candidate_status_columns:
            continue
        time_col = profile.candidate_timestamp_column
        entity_fk = next((fk for fk in table.foreign_keys if len(fk.columns) == 1), None)
        if time_col is None or entity_fk is None:
            continue
        target_table = f"{entity_fk.referenced_schema}.{entity_fk.referenced_table}"
        target_profile = profiles_by_table.get(target_table)
        if target_profile is None or not target_profile.candidate_status_columns:
            continue
        candidates.append(
            StatusTransitionLagCandidate(
                history_table=table.qualified_name,
                entity_column=entity_fk.columns[0],
                time_column=time_col,
                status_column=profile.candidate_status_columns[0],
                target_table=target_table,
                target_column=target_profile.candidate_status_columns[0],
            )
        )
    return candidates


def build_status_transition_lag_query(
    plan: TableSamplingPlan, candidate: StatusTransitionLagCandidate
) -> Any:
    status_q = f'"{candidate.status_column}"'
    time_q = f'"{candidate.time_column}"'
    entity_q = f'"{candidate.entity_column}"'
    # `raw_query` (R2's escape hatch): a window function over a subquery doesn't fit
    # `select_from`'s single-GROUP-BY shape.
    sql = (
        f"SELECT prev_status AS from_status, status AS to_status, "
        f"count(*) AS transition_count FROM ("
        f"SELECT {status_q} AS status, "
        f"LAG({status_q}) OVER (PARTITION BY {entity_q} ORDER BY {time_q}) AS prev_status "
        f"FROM {plan.source_sql}"
        f") lagged WHERE prev_status IS NOT NULL AND prev_status <> status "
        f"GROUP BY prev_status, status ORDER BY transition_count DESC LIMIT 200"
    )
    return raw_query(sql, approximate=plan.approximate)


def evaluate_status_transition_lag(
    candidate: StatusTransitionLagCandidate, result: ResultSet
) -> MinedRule | None:
    rows = _row_dicts(result)
    total = sum(int(r["transition_count"]) for r in rows)
    if total < MIN_SUPPORT:
        return None
    threshold = max(5, total * 0.001)
    allowed = [
        (r["from_status"], r["to_status"]) for r in rows if int(r["transition_count"]) >= threshold
    ]
    if not allowed:
        return None
    violations = sum(
        int(r["transition_count"])
        for r in rows
        if (r["from_status"], r["to_status"]) not in allowed
    )
    violation_rate = violations / total if total else 0.0
    evidence = RuleEvidence(
        support=total, violations=violations, violation_rate=violation_rate, checked_at=_now()
    )
    params = {
        "history": {
            "table": candidate.history_table,
            "entity_column": candidate.entity_column,
            "time_column": candidate.time_column,
            "status_column": candidate.status_column,
        },
        "target": {"table": candidate.target_table, "column": candidate.target_column},
        "allowed": [list(t) for t in allowed],
    }
    return MinedRule(
        type="status_transition",
        table=candidate.target_table,
        columns=[candidate.target_column],
        params=params,
        soft=violations > 0,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


def build_status_transition_query(
    plan: TableSamplingPlan, candidate: StatusTransitionCandidate
) -> Any:
    return select_from(
        plan,
        f'"{candidate.from_column}" AS from_status, "{candidate.to_column}" AS to_status, '
        "count(*) AS transition_count",
        group_by=f'"{candidate.from_column}", "{candidate.to_column}"',
        order_by="transition_count DESC",
        limit=200,
    )


def evaluate_status_transition(
    candidate: StatusTransitionCandidate, result: ResultSet
) -> MinedRule | None:
    rows = _row_dicts(result)
    total = sum(int(r["transition_count"]) for r in rows)
    if total < MIN_SUPPORT:
        return None
    threshold = max(5, total * 0.001)
    allowed = [
        (r["from_status"], r["to_status"]) for r in rows if int(r["transition_count"]) >= threshold
    ]
    if not allowed:
        return None
    violations = sum(
        int(r["transition_count"])
        for r in rows
        if (r["from_status"], r["to_status"]) not in allowed
    )
    violation_rate = violations / total if total else 0.0
    evidence = RuleEvidence(
        support=total, violations=violations, violation_rate=violation_rate, checked_at=_now()
    )
    params = {
        "history": {
            "table": candidate.history_table,
            "entity_column": candidate.entity_column,
            "time_column": candidate.time_column,
            "from_column": candidate.from_column,
            "to_column": candidate.to_column,
        },
        "target": {"table": candidate.target_table, "column": candidate.target_column},
        "allowed": [list(t) for t in allowed],
    }
    return MinedRule(
        type="status_transition",
        table=candidate.target_table,
        columns=[candidate.target_column],
        params=params,
        soft=violations > 0,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


# ---- column_comparison -----------------------------------------------------------------------


@dataclass(frozen=True)
class ColumnComparisonCandidate:
    left_table: str
    left_column: str
    op: str
    right_table: str
    right_column: str
    join_sql: str | None = None  # None for a same-table comparison


def build_column_comparison_query(
    plan: TableSamplingPlan, candidate: ColumnComparisonCandidate
) -> Any:
    if candidate.join_sql is None:
        # Same-table, same-row comparison: no join needed, both columns come from one row.
        left = f'"{candidate.left_column}"'
        right = f'"{candidate.right_column}"'
        return select_from(
            plan,
            f"count(*) FILTER (WHERE NOT ({left} {candidate.op} {right})) AS violations, "
            "count(*) AS support",
            where=f"{left} IS NOT NULL AND {right} IS NOT NULL",
        )
    # One-hop across a relationship (R6): `join_sql` is a trusted, analyzer-built FROM/JOIN
    # fragment aliasing the left table `l` and the right table `r`.
    left = f'l."{candidate.left_column}"'
    right = f'r."{candidate.right_column}"'
    sql = (
        f"SELECT count(*) FILTER (WHERE NOT ({left} {candidate.op} {right})) AS violations, "
        f"count(*) AS support FROM {candidate.join_sql} "
        f"WHERE {left} IS NOT NULL AND {right} IS NOT NULL"
    )
    return raw_query(sql, approximate=plan.approximate)


async def fetch_column_comparison_violations(
    builder: BoundedQueryBuilder,
    plan: TableSamplingPlan,
    candidate: ColumnComparisonCandidate,
    *,
    pk_columns: list[str],
    limit: int = MAX_SAMPLE_VIOLATIONS,
) -> list[dict[str, Any]]:
    """Mirrors `build_column_comparison_query`'s violation predicate (R7 row-level evidence). For
    a same-table comparison this is `pk_columns` from the (one) table; for a cross-table/joined
    comparison it's the LEFT table's primary key (the row `pk_columns` must belong to, since
    `join_sql` aliases it `l`), aliased back to its bare column names."""
    if candidate.join_sql is None:
        left = f'"{candidate.left_column}"'
        right = f'"{candidate.right_column}"'
        where = f"NOT ({left} {candidate.op} {right})"
        extra = list(dict.fromkeys([candidate.left_column, candidate.right_column]))
        return await _fetch_sample_violations(
            builder, plan, pk_columns=pk_columns, extra_columns=extra, where=where
        )
    if not pk_columns:
        return []
    left = f'l."{candidate.left_column}"'
    right = f'r."{candidate.right_column}"'
    # Aliased by table+column, never the bare column name: `left_column`/`right_column` are
    # commonly the SAME name on both sides of a cross-table comparison (e.g. both "amount"), and
    # `AS "amount"` twice would collapse to one key, silently dropping the left side's value from
    # the result (a real bug found end to end: a sample violation showed only the right table's
    # value, under a key that looked like it belonged to the rule's own table).
    left_alias = f"{candidate.left_table}.{candidate.left_column}"
    right_alias = f"{candidate.right_table}.{candidate.right_column}"
    pk_select = ", ".join(f'l."{c}" AS "{c}"' for c in pk_columns)
    extra_select = (
        f'{left} AS "{left_alias}", {right} AS "{right_alias}"'
    )
    sql = (
        f"SELECT {pk_select}, {extra_select} FROM {candidate.join_sql} "
        f"WHERE NOT ({left} {candidate.op} {right}) "
        f"AND {left} IS NOT NULL AND {right} IS NOT NULL LIMIT {int(limit)}"
    )
    result = await builder.run(raw_query(sql, approximate=plan.approximate))
    return [_mask_row(row) for row in _row_dicts(result)]


def _is_bare_time_type(data_type: str) -> bool:
    """A plain time-of-day (`time`/`time with(out) time zone`) has no date part, so it has no
    sensible `<=` comparison against a `date`/`timestamp` column even though `classify_column`
    lumps all three under the "date" kind - found live against AdventureWorks's `Employee`
    table ("StartTime" is `time`, compared against the `timestamp` "ModifiedDate"): `operator
    does not exist: time without time zone <= timestamp without time zone`, since Postgres has no
    implicit cast between the two domains."""
    lowered = data_type.lower()
    return "time" in lowered and "timestamp" not in lowered


def candidates_same_table_comparison(
    table: TableSnapshot, profile: TableProfile
) -> list[ColumnComparisonCandidate]:
    """Same-table date/numeric pairs with compatible semantic types (R7): both directions of
    `<=` are proposed for every pair so the data decides which (if either) actually holds, rather
    than guessing from column names which side is "larger"."""
    money_cols = profile.candidate_money_columns
    data_type_by_name = {c.name: c.data_type for c in table.columns}
    date_cols = [
        c.name
        for c in profile.columns
        if c.kind == "date" and not _is_bare_time_type(data_type_by_name.get(c.name, ""))
    ]
    candidates: list[ColumnComparisonCandidate] = []
    for group in (money_cols, date_cols):
        for i, left_col in enumerate(group):
            for right_col in group[i + 1 :]:
                candidates.append(
                    ColumnComparisonCandidate(
                        profile.table, left_col, "<=", profile.table, right_col
                    )
                )
                candidates.append(
                    ColumnComparisonCandidate(
                        profile.table, right_col, "<=", profile.table, left_col
                    )
                )
    return candidates


def candidates_cross_table_comparison(
    tables: list[TableSnapshot],
    relationships: list[Relationship],
    profiles_by_table: dict[str, TableProfile],
) -> list[ColumnComparisonCandidate]:
    """One-hop pairs across an R6 relationship comparing money-like columns, plus "sibling"
    tables that both reference the same parent (e.g. `shipments.order_id` and
    `payments.order_id` both referencing `orders`), joined directly on their shared foreign key
    without needing the parent table itself. Both directions of `<=`/`>=` are proposed; the
    checked violation rate decides which (if either) is suggested (R7)."""
    by_name = {t.qualified_name: t for t in tables}
    candidates: list[ColumnComparisonCandidate] = []
    # Shared across BOTH loops below (direct relationship, then sibling-via-shared-parent): two
    # tables can be connected both ways at once (e.g. `refunds` has a direct FK to `payments` AND
    # both reference `orders`) - a real bug found end to end, the same shape as the sibling-vs-
    # sibling duplicate already guarded below. Without this, the sibling loop re-generates the
    # identical money/date column-comparison candidate the direct-relationship loop already made,
    # and since the persisted rule's subject doesn't encode which join was used, the duplicates
    # collide on knowledge_items' unique constraint.
    seen_pairs: set[frozenset[str]] = set()

    for rel in relationships:
        pair_key = frozenset((rel.child_table, rel.parent_table))
        if pair_key in seen_pairs:
            continue  # another relationship between this same pair already covered it
        left = by_name.get(rel.child_table)
        right = by_name.get(rel.parent_table)
        if left is None or right is None:
            continue
        left_profile = profiles_by_table.get(left.qualified_name)
        right_profile = profiles_by_table.get(right.qualified_name)
        if left_profile is None or right_profile is None:
            continue
        seen_pairs.add(pair_key)
        candidates.extend(
            _both_directions(
                left.qualified_name,
                rel.child_columns[0],
                left_profile.candidate_money_columns,
                right.qualified_name,
                rel.parent_columns[0],
                right_profile.candidate_money_columns,
            )
        )

    by_parent: dict[str, list[Relationship]] = {}
    for rel in relationships:
        by_parent.setdefault(rel.parent_table, []).append(rel)
    for rels in by_parent.values():
        for i, rel_a in enumerate(rels):
            for rel_b in rels[i + 1 :]:
                if rel_a.child_table == rel_b.child_table:
                    continue
                # Two siblings can share more than one parent (e.g. Pagila's payment partitions
                # each reference customer, rental AND staff) - a real bug found end to end: each
                # shared parent re-generated the identical money/date column-comparison candidates
                # for the same table pair, and since the persisted rule's params/subject don't
                # encode which join was used, the duplicates collided on knowledge_items' unique
                # constraint. Process each unordered table pair only once.
                pair_key = frozenset((rel_a.child_table, rel_b.child_table))
                if pair_key in seen_pairs:
                    continue
                seen_pairs.add(pair_key)
                table_a = by_name.get(rel_a.child_table)
                table_b = by_name.get(rel_b.child_table)
                if table_a is None or table_b is None:
                    continue
                profile_a = profiles_by_table.get(table_a.qualified_name)
                profile_b = profiles_by_table.get(table_b.qualified_name)
                if profile_a is None or profile_b is None:
                    continue
                date_a = [
                    c.name
                    for c in table_a.columns
                    if _column_kind(profile_a, c.name) == "date"
                    and not _is_bare_time_type(c.data_type)
                ]
                date_b = [
                    c.name
                    for c in table_b.columns
                    if _column_kind(profile_b, c.name) == "date"
                    and not _is_bare_time_type(c.data_type)
                ]
                # Paired separately per category (never money against date): a combined list
                # here let `_both_directions`'s plain cross product pair a money column against a
                # date column (a real bug found end to end: "operator does not exist: numeric <=
                # timestamp with time zone").
                for left_cols, right_cols in (
                    (profile_a.candidate_money_columns, profile_b.candidate_money_columns),
                    (date_a, date_b),
                ):
                    candidates.extend(
                        _both_directions(
                            table_a.qualified_name,
                            rel_a.child_columns[0],
                            left_cols,
                            table_b.qualified_name,
                            rel_b.child_columns[0],
                            right_cols,
                        )
                    )
    return candidates


def _column_kind(profile: TableProfile, column_name: str) -> str | None:
    return next((c.kind for c in profile.columns if c.name == column_name), None)


def _both_directions(
    left_table: str,
    left_join_column: str,
    left_columns: list[str],
    right_table: str,
    right_join_column: str,
    right_columns: list[str],
) -> list[ColumnComparisonCandidate]:
    left_quoted = quote_qualified_name(left_table)
    right_quoted = quote_qualified_name(right_table)
    forward_join = (
        f'{left_quoted} l JOIN {right_quoted} r ON l."{left_join_column}" = r."{right_join_column}"'
    )
    backward_join = (
        f'{right_quoted} l JOIN {left_quoted} r ON l."{right_join_column}" = r."{left_join_column}"'
    )
    candidates = []
    for lcol in left_columns:
        for rcol in right_columns:
            candidates.append(
                ColumnComparisonCandidate(
                    left_table, lcol, "<=", right_table, rcol, join_sql=forward_join
                )
            )
            candidates.append(
                ColumnComparisonCandidate(
                    right_table, rcol, "<=", left_table, lcol, join_sql=backward_join
                )
            )
    return candidates


def evaluate_column_comparison(
    candidate: ColumnComparisonCandidate, result: ResultSet
) -> MinedRule | None:
    row = _row_dicts(result)[0] if result.rows else {"violations": 0, "support": 0}
    support = int(row.get("support") or 0)
    violations = int(row.get("violations") or 0)
    if support < MIN_SUPPORT:
        return None
    violation_rate = violations / support
    if violation_rate > (1 - 0.995):
        return None
    evidence = RuleEvidence(
        support=support, violations=violations, violation_rate=violation_rate, checked_at=_now()
    )
    params = {
        "left": {"table": candidate.left_table, "column": candidate.left_column},
        "op": candidate.op,
        "right": {"table": candidate.right_table, "column": candidate.right_column},
    }
    return MinedRule(
        type="column_comparison",
        table=candidate.left_table,
        columns=[candidate.left_column],
        params=params,
        soft=violations > 0,
        evidence=evidence,
        confidence=confidence_from_evidence(evidence),
    )


__all__ = [
    "MIN_SUPPORT",
    "MAX_VIOLATION_RATE",
    "UNIQUE_APPROXIMATE_CONFIDENCE_PENALTY",
    "AllowedValuesCandidate",
    "candidates_allowed_values",
    "build_allowed_values_split_query",
    "evaluate_allowed_values",
    "RangeCandidate",
    "candidates_range",
    "build_range_check_query",
    "fetch_range_violations",
    "evaluate_range",
    "UniqueCandidate",
    "candidates_unique",
    "build_unique_check_query",
    "evaluate_unique",
    "NotNullCandidate",
    "candidates_not_null",
    "build_not_null_check_query",
    "evaluate_not_null",
    "StatusTransitionCandidate",
    "detect_status_transition_candidates",
    "build_status_transition_query",
    "evaluate_status_transition",
    "StatusTransitionLagCandidate",
    "detect_status_transition_lag_candidates",
    "build_status_transition_lag_query",
    "evaluate_status_transition_lag",
    "ColumnComparisonCandidate",
    "build_column_comparison_query",
    "fetch_column_comparison_violations",
    "evaluate_column_comparison",
    "MAX_SAMPLE_VIOLATIONS",
]
