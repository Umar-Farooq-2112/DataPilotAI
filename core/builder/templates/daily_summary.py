"""`daily_summary` (R3.1, agent): schedule -> db_read (counts/sums over the last 24h) -> ai_step
(summary) -> notify in-app."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import (
    ai_step_node,
    db_read_node,
    edge,
    notify_node,
    quote_ident,
    schedule_trigger,
    workflow_def,
)
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "daily_summary"


class DailySummaryTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "agent"
    priority: int = 10

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            ts = km.timestamp_column(table)
            money = km.money_column(table)
            if ts is not None and money is not None:
                extra = {"timestamp_column": ts, "money_column": money}
                matches.append(Match(table=table, extra=extra))
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        ts = quote_ident(match.extra["timestamp_column"])
        money = quote_ident(match.extra["money_column"])
        sql = (
            f"SELECT count(*) AS n, coalesce(sum({money}), 0) AS total "
            f"FROM {quote_qualified_name(match.table)} WHERE {ts} >= now() - interval '24 hours'"
        )
        result = await executor.run_select(sql, {}, max_rows=1, timeout_s=15)
        row = result.rows[0] if result.rows else [0, 0]
        return {"count": int(row[0]), "total": float(row[1]), "approximate": False}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        ts = match.extra["timestamp_column"]
        money = match.extra["money_column"]
        ts_q, money_q = quote_ident(ts), quote_ident(money)
        read = db_read_node(
            "read",
            f"SELECT count(*) AS n, coalesce(sum({money_q}), 0) AS total "
            f"FROM {quote_qualified_name(table)} WHERE {ts_q} >= now() - interval '24 hours'",
        )
        summary = ai_step_node(
            "summarize",
            "Write a short, friendly daily summary of this table's activity in the last 24 hours.",
            inputs={"rows": "read.rows"},
            output_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
        )
        notify = notify_node("notify", f"Daily summary: {table}", "{{ summarize.output.message }}")
        return workflow_def(
            name=f"Daily summary: {table}",
            description=f"A daily count/total summary of {table}, posted in-app.",
            trigger=schedule_trigger("0 8 * * *"),
            nodes=[read, summary, notify],
            edges=[edge("read", "summarize"), edge("summarize", "notify")],
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables[match.table]
        impact = ranking.impact_from_count(
            count=evidence["count"], role=meaning.role, saturation=200
        )
        confidence = meaning.confidence
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = DailySummaryTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "DailySummaryTemplate"]
