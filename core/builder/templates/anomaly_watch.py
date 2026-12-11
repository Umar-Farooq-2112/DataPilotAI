"""`anomaly_watch` (R3.4, agent): yesterday's count vs. the trailing 7-day average ->
`transform`+`condition` (threshold +-30% default) -> `ai_step` explanation -> `notify`. Needs a
`trend` knowledge item (R3)."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import (
    ai_step_node,
    condition_node,
    db_read_node,
    edge,
    notify_node,
    quote_ident,
    schedule_trigger,
    transform_node,
    workflow_def,
)
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "anomaly_watch"
DEFAULT_THRESHOLD_PCT = 30.0


class AnomalyWatchTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "agent"
    priority: int = 7

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table, trend in km.trends.items():
            matches.append(Match(table=table, extra={"timestamp_column": trend.timestamp_column}))
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        ts = quote_ident(match.extra["timestamp_column"])
        sql = (
            f"SELECT "
            f"count(*) FILTER (WHERE {ts} >= date_trunc('day', now()) - interval '1 day' "
            f"AND {ts} < date_trunc('day', now())) AS yesterday, "
            f"count(*) FILTER (WHERE {ts} >= date_trunc('day', now()) - interval '8 days' "
            f"AND {ts} < date_trunc('day', now()) - interval '1 day') / 7.0 AS trailing_avg "
            f"FROM {quote_qualified_name(match.table)}"
        )
        result = await executor.run_select(sql, {}, max_rows=1, timeout_s=15)
        row = result.rows[0] if result.rows else [0, 0]
        yesterday, trailing_avg = float(row[0]), float(row[1])
        diff_pct = 0.0 if trailing_avg == 0 else (yesterday - trailing_avg) / trailing_avg * 100
        km_trend_approx = match.extra.get("approximate", False)
        return {
            "yesterday": yesterday,
            "trailing_avg": trailing_avg,
            "diff_pct": round(diff_pct, 1),
            "approximate": km_trend_approx,
        }

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        ts_q = quote_ident(match.extra["timestamp_column"])
        read = db_read_node(
            "read",
            f"SELECT "
            f"count(*) FILTER (WHERE {ts_q} >= date_trunc('day', now()) - interval '1 day' "
            f"AND {ts_q} < date_trunc('day', now())) AS yesterday, "
            f"count(*) FILTER (WHERE {ts_q} >= date_trunc('day', now()) - interval '8 days' "
            f"AND {ts_q} < date_trunc('day', now()) - interval '1 day') / 7.0 AS trailing_avg "
            f"FROM {quote_qualified_name(table)}",
            max_rows=1,
        )
        transform = transform_node(
            "diff",
            "read.rows",
            [
                {
                    "op": "map",
                    "fields": {
                        "yesterday": "item.yesterday",
                        "trailing_avg": "item.trailing_avg",
                        "diff_pct": "(item.yesterday - item.trailing_avg) "
                        "/ item.trailing_avg * 100",
                    },
                }
            ],
        )
        condition = condition_node(
            "check",
            f"diff.result[0].diff_pct > {DEFAULT_THRESHOLD_PCT} or "
            f"diff.result[0].diff_pct < -{DEFAULT_THRESHOLD_PCT}",
        )
        explain = ai_step_node(
            "explain",
            f"Explain this anomaly in daily activity for {table} in one or two sentences.",
            inputs={"diff": "diff.result[0]"},
            output_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
        )
        notify = notify_node(
            "notify", f"Anomaly detected: {table}", "{{ explain.output.message }}"
        )
        return workflow_def(
            name=f"Anomaly watch: {table}",
            description=f"Flags when {table}'s daily volume deviates more than "
            f"{DEFAULT_THRESHOLD_PCT:.0f}% from its trailing 7-day average.",
            trigger=schedule_trigger("0 8 * * *"),
            nodes=[read, transform, condition, explain, notify],
            edges=[
                edge("read", "diff"),
                edge("diff", "check"),
                edge("check", "explain", "true"),
                edge("explain", "notify"),
            ],
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables.get(match.table)
        role = meaning.role if meaning is not None else "other"
        magnitude = min(1.0, abs(evidence["diff_pct"]) / 100.0)
        impact = ranking.impact_from_count(count=int(magnitude * 100), role=role, saturation=60)
        confidence = meaning.confidence if meaning is not None else 0.6
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = AnomalyWatchTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "AnomalyWatchTemplate", "DEFAULT_THRESHOLD_PCT"]
