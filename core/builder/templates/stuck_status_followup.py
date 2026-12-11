"""`stuck_status_followup` (R3.2, agent): rows stuck in a non-terminal status for N days ->
`for_each` -> `ai_step` message -> optional `db_write` status update (only with an explicit
follow-up status) -> `notify`.
"""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import (
    ai_step_node,
    db_read_node,
    db_write_node,
    edge,
    for_each_node,
    notify_node,
    quote_ident,
    schedule_trigger,
    workflow_def,
)
from core.builder.status_heuristics import explicit_followup_value, non_terminal_values
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "stuck_status_followup"
DEFAULT_DAYS = 7


class StuckStatusFollowupTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "agent"
    priority: int = 9

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            ts = km.timestamp_column(table)
            if ts is None:
                continue
            for rule in km.rules_for(table):
                if rule.type != "allowed_values" or len(rule.columns) != 1:
                    continue
                status_column = rule.columns[0]
                values = rule.params.get("values", [])
                non_terminal = non_terminal_values(values)
                if not non_terminal:
                    continue
                pk = km.primary_key(table)
                followup = explicit_followup_value(values) if km.is_writable(table) and pk else None
                non_pii = km.non_pii_columns(table)
                if not non_pii:
                    continue
                matches.append(
                    Match(
                        table=table,
                        extra={
                            "timestamp_column": ts,
                            "status_column": status_column,
                            "non_terminal": non_terminal,
                            "followup_status": followup,
                            "pk_columns": list(pk) if pk else ["id"],
                            "non_pii_columns": non_pii,
                            "rule_confidence": rule.confidence,
                        },
                    )
                )
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        ts = quote_ident(match.extra["timestamp_column"])
        status_col = quote_ident(match.extra["status_column"])
        non_terminal = match.extra["non_terminal"]
        params = {f"v{i}": v for i, v in enumerate(non_terminal)}
        in_list = ", ".join(f":{k}" for k in params)
        params["days"] = DEFAULT_DAYS
        table_sql = quote_qualified_name(match.table)
        count_sql = (
            f"SELECT count(*) AS n FROM {table_sql} WHERE {status_col} IN ({in_list}) "
            f"AND {ts} < now() - (:days || ' days')::interval"
        )
        total_sql = f"SELECT count(*) AS n FROM {table_sql}"
        count_result = await executor.run_select(count_sql, params, max_rows=1, timeout_s=15)
        total_result = await executor.run_select(total_sql, {}, max_rows=1, timeout_s=15)
        stuck = int(count_result.rows[0][0]) if count_result.rows else 0
        total = int(total_result.rows[0][0]) if total_result.rows else 0
        return {"stuck_count": stuck, "total": total, "days": DEFAULT_DAYS, "approximate": False}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        table_sql = quote_qualified_name(table)
        ts = match.extra["timestamp_column"]
        status_column = match.extra["status_column"]
        non_terminal = match.extra["non_terminal"]
        followup = match.extra["followup_status"]
        ts_q, status_q = quote_ident(ts), quote_ident(status_column)
        pk_columns = match.extra.get("pk_columns") or ["id"]
        pk = pk_columns[0]
        days = evidence.get("days", DEFAULT_DAYS)
        params = {f"v{i}": v for i, v in enumerate(non_terminal)}
        in_list = ", ".join(f":{k}" for k in params)
        params["days"] = days

        select_columns = list(
            dict.fromkeys([*pk_columns, status_column, ts, *match.extra["non_pii_columns"]])
        )
        select_list = ", ".join(quote_ident(c) for c in select_columns)
        find = db_read_node(
            "find",
            f"SELECT {select_list} FROM {table_sql} WHERE {status_q} IN ({in_list}) "
            f"AND {ts_q} < now() - (:days || ' days')::interval",
            params=params,
        )
        loop = for_each_node("loop", "find.rows")
        message = ai_step_node(
            "message",
            "Write a short, polite follow-up message for this record.",
            inputs={"record": "loop.item"},
            output_schema={
                "type": "object",
                "properties": {"message": {"type": "string"}},
                "required": ["message"],
            },
        )
        nodes = [find, loop, message]
        done_edges = [edge("find", "loop"), edge("loop", "message", "each")]

        if followup is not None:
            update = db_write_node(
                "update_status",
                f"UPDATE {table_sql} SET {status_q} = :new_status WHERE {quote_ident(pk)} = :pk",
                params={"new_status": followup, "pk": {"path": f"loop.item.{pk}"}},
                approval="always",
            )
            nodes.append(update)
            done_edges.append(edge("message", "update_status"))
            notify = notify_node(
                "notify",
                f"Followed up: {table}",
                f"Followed up on {{{{ find.row_count }}}} {table} rows stuck for over {days} days.",
            )
            nodes.append(notify)
            done_edges.append(edge("loop", "notify", "done"))
        else:
            notify = notify_node(
                "notify",
                f"Stuck records: {table}",
                f"{{{{ find.row_count }}}} {table} rows have been stuck for over {days} days.",
            )
            nodes.append(notify)
            done_edges.append(edge("loop", "notify", "done"))

        return workflow_def(
            name=f"Stuck status follow-up: {table}",
            description=f"Follows up on {table} rows stuck in a non-terminal status.",
            trigger=schedule_trigger("0 9 * * *"),
            nodes=nodes,
            edges=done_edges,
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables[match.table]
        impact = ranking.impact_from_share(
            affected=evidence["stuck_count"], total=evidence["total"], role=meaning.role
        )
        confidence = min(meaning.confidence, match.extra["rule_confidence"])
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = StuckStatusFollowupTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "StuckStatusFollowupTemplate", "DEFAULT_DAYS"]
