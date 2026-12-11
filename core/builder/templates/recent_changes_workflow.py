"""`recent_changes_workflow` (R3.10, workflow): a manual-run workflow listing rows changed in a
given window (an `updated_at`/similar timestamp column, independent of `daily_summary`'s
schedule)."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import (
    db_read_node,
    edge,
    manual_trigger,
    notify_node,
    quote_ident,
    workflow_def,
)
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "recent_changes_workflow"
INPUT_SCHEMA = {
    "type": "object",
    "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7}},
    "required": ["days"],
}


class RecentChangesWorkflowTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "workflow"
    priority: int = 3

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            ts = km.timestamp_column(table)
            non_pii = km.non_pii_columns(table)
            if ts is not None and non_pii:
                matches.append(
                    Match(table=table, extra={"timestamp_column": ts, "non_pii_columns": non_pii})
                )
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        ts = quote_ident(match.extra["timestamp_column"])
        sql = (
            f"SELECT count(*) AS n FROM {quote_qualified_name(match.table)} "
            f"WHERE {ts} >= now() - interval '7 days'"
        )
        result = await executor.run_select(sql, {}, max_rows=1, timeout_s=15)
        count = int(result.rows[0][0]) if result.rows else 0
        return {"recent_count": count, "approximate": False}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        ts_q = quote_ident(match.extra["timestamp_column"])
        select_list = ", ".join(quote_ident(c) for c in match.extra["non_pii_columns"])
        read = db_read_node(
            "read",
            f"SELECT {select_list} FROM {quote_qualified_name(table)} WHERE {ts_q} >= now() - "
            f"(:days || ' days')::interval ORDER BY {ts_q} DESC",
            params={"days": {"path": "trigger.input.days"}},
            max_rows=500,
        )
        notify = notify_node(
            "notify", f"Recent changes: {table}", "{{ read.row_count }} rows changed."
        )
        return workflow_def(
            name=f"Recent changes: {table}",
            description=f"Lists {table} rows changed in a given window (manual run).",
            trigger=manual_trigger(INPUT_SCHEMA),
            nodes=[read, notify],
            edges=[edge("read", "notify")],
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables.get(match.table)
        role = meaning.role if meaning is not None else "other"
        impact = ranking.impact_from_count(
            count=evidence["recent_count"], role=role, saturation=500
        )
        confidence = meaning.confidence if meaning is not None else 0.6
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = RecentChangesWorkflowTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "RecentChangesWorkflowTemplate"]
