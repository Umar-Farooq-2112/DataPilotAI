"""`rule_violation_watch` (R3.5, agent): one suggestion per confirmed `not_null`,
`column_comparison`, `range` or `unique` rule: a scheduled count-of-violations query, notifying
with samples when above zero.

shortcut: `column_comparison` rules that hop through another table (`via` non-empty) are skipped
(same-table comparisons only); a cross-table violation-count query needs the join path that
`core/analyzer/rules/miners.py` already resolves at mining time but this template has no analyzer
dependency on. Upgrade: reuse `miners.build_column_comparison_query` directly once it accepts an
arbitrary `QueryExecutor` instead of only a `BoundedQueryBuilder` plan.
"""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap, RuleInfo
from core.builder.spec_helpers import (
    ai_step_node,
    condition_node,
    db_read_node,
    edge,
    notify_node,
    quote_ident,
    schedule_trigger,
    workflow_def,
)
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "rule_violation_watch"

_OP_SQL = {"<=": "<=", "<": "<", ">=": ">=", ">": ">", "==": "="}


def _violation_query(rule: RuleInfo) -> tuple[str, dict[str, Any]] | None:
    """Builds the count-of-violations `SELECT`, always with bound parameters (CLAUDE.md: "use
    bound parameters only")."""
    table = quote_qualified_name(rule.table)
    if rule.type == "not_null":
        column = quote_ident(rule.columns[0])
        where = f"{column} IS NULL"
        params: dict[str, Any] = {}
        when = rule.params.get("when")
        if when:
            when_col = quote_ident(when["column"])
            keys = [f"w{i}" for i in range(len(when["in"]))]
            params = dict(zip(keys, when["in"], strict=True))
            in_list = ", ".join(f":{k}" for k in keys)
            where = f"({where}) AND {when_col} IN ({in_list})"
        return f"SELECT count(*) AS n FROM {table} WHERE {where}", params
    if rule.type == "range":
        column = quote_ident(rule.columns[0])
        clauses = []
        params = {}
        if rule.params.get("min") is not None:
            op = "<" if rule.params.get("min_exclusive") else "<="
            clauses.append(f"{column} {op} :min_bound")
            params["min_bound"] = rule.params["min"]
        if rule.params.get("max") is not None:
            clauses.append(f"{column} > :max_bound")
            params["max_bound"] = rule.params["max"]
        if not clauses:
            return None
        return f"SELECT count(*) AS n FROM {table} WHERE {' OR '.join(clauses)}", params
    if rule.type == "unique":
        columns = ", ".join(quote_ident(c) for c in rule.columns)
        return (
            f"SELECT coalesce(sum(n - 1), 0) AS n FROM "
            f"(SELECT count(*) AS n FROM {table} GROUP BY {columns} HAVING count(*) > 1) d",
            {},
        )
    if rule.type == "column_comparison" and not rule.params.get("via"):
        left = quote_ident(rule.params["left"]["column"])
        right = quote_ident(rule.params["right"]["column"])
        cmp_op = _OP_SQL.get(rule.params["op"])
        if cmp_op is None:
            return None
        return f"SELECT count(*) AS n FROM {table} WHERE NOT ({left} {cmp_op} {right})", {}
    return None


class RuleViolationWatchTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "agent"
    priority: int = 6

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table, rules in km.rules.items():
            for rule in rules:
                if rule.soft:
                    continue
                if _violation_query(rule) is None:
                    continue
                non_pii = km.non_pii_columns(table)
                if not non_pii:
                    continue
                matches.append(
                    Match(
                        table=table,
                        extra={"rule": rule, "non_pii_columns": non_pii},
                    )
                )
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        rule: RuleInfo = match.extra["rule"]
        query = _violation_query(rule)
        assert query is not None
        sql, params = query
        result = await executor.run_select(sql, params, max_rows=1, timeout_s=15)
        violations = int(result.rows[0][0]) if result.rows else 0
        return {"violations": violations, "support": rule.support, "approximate": rule.approximate}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        rule: RuleInfo = match.extra["rule"]
        table = match.table
        query = _violation_query(rule)
        assert query is not None
        sql, params = query
        count_read = db_read_node("count", sql, params=params, max_rows=1)
        check = condition_node("check", "count.rows[0].n > 0")
        select_list = ", ".join(quote_ident(c) for c in match.extra["non_pii_columns"][:10])
        samples = db_read_node(
            "samples",
            f"SELECT {select_list} FROM {quote_qualified_name(table)} LIMIT 5",
            max_rows=5,
        )
        explain = ai_step_node(
            "explain",
            f"Summarize this data-quality rule violation on {table} ({rule.type} on "
            f"{', '.join(rule.columns)}) in one or two sentences, using the sample rows "
            "as context.",
            inputs={"samples": "samples.rows", "count": "count.rows[0].n"},
            output_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
        )
        notify = notify_node(
            "notify", f"Rule violations: {table}", "{{ explain.output.message }}"
        )
        return workflow_def(
            name=f"Rule violation watch: {table}.{','.join(rule.columns)}",
            description=f"Watches confirmed rule {rule.type} on {table} for violations.",
            trigger=schedule_trigger("0 7 * * *"),
            nodes=[count_read, check, samples, explain, notify],
            edges=[
                edge("count", "check"),
                edge("check", "samples", "true"),
                edge("samples", "explain"),
                edge("explain", "notify"),
            ],
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        rule: RuleInfo = match.extra["rule"]
        meaning = km.tables.get(match.table)
        role = meaning.role if meaning is not None else "other"
        impact = ranking.impact_from_share(
            affected=evidence["violations"], total=max(evidence["support"], 1), role=role
        )
        confidence = rule.confidence
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = RuleViolationWatchTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "RuleViolationWatchTemplate"]
