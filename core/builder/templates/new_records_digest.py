"""`new_records_digest` (R3.3, agent): a digest of rows created in the last day -> schedule ->
`db_read` -> `ai_step` summary -> `notify`."""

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

TEMPLATE_ID = "new_records_digest"


class NewRecordsDigestTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "agent"
    priority: int = 8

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
            f"WHERE {ts} >= now() - interval '1 day'"
        )
        result = await executor.run_select(sql, {}, max_rows=1, timeout_s=15)
        count = int(result.rows[0][0]) if result.rows else 0
        return {"new_count": count, "approximate": False}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        ts_q = quote_ident(match.extra["timestamp_column"])
        select_list = ", ".join(quote_ident(c) for c in match.extra["non_pii_columns"])
        read = db_read_node(
            "read",
            f"SELECT {select_list} FROM {quote_qualified_name(table)} "
            f"WHERE {ts_q} >= now() - interval '1 day' ORDER BY {ts_q} DESC",
            max_rows=50,
        )
        summary = ai_step_node(
            "summarize",
            f"Write a short digest of new {table} records created in the last day.",
            inputs={"rows": "read.rows"},
            output_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
        )
        notify = notify_node("notify", f"New {table} records", "{{ summarize.output.message }}")
        return workflow_def(
            name=f"New records digest: {table}",
            description=f"A daily digest of rows added to {table}.",
            trigger=schedule_trigger("0 8 * * *"),
            nodes=[read, summary, notify],
            edges=[edge("read", "summarize"), edge("summarize", "notify")],
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables[match.table]
        impact = ranking.impact_from_count(
            count=evidence["new_count"], role=meaning.role, saturation=300
        )
        confidence = meaning.confidence
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = NewRecordsDigestTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "NewRecordsDigestTemplate"]
