"""`status_update_tool` (R3.9, mcp_tool, write): `update_<entity>_status` where a status column has
a confirmed `allowed_values` rule (and a confirmed `status_transition` rule if present); always
requires approval in v1."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import mcp_tool_spec, quote_ident
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "status_update_tool"


def _entity_name(table: str) -> str:
    return table.rpartition(".")[2]


class StatusUpdateToolTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "mcp_tool"
    priority: int = 4

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            pk = km.primary_key(table)
            if pk is None or not km.is_writable(table):
                continue
            for rule in km.rules_for(table):
                if rule.type != "allowed_values" or len(rule.columns) != 1:
                    continue
                transition = km.rule_for_column(table, rule.columns[0], "status_transition")
                matches.append(
                    Match(
                        table=table,
                        extra={
                            "pk": list(pk),
                            "status_column": rule.columns[0],
                            "allowed_values": rule.params.get("values", []),
                            "rule_confidence": rule.confidence,
                            "has_transition_rule": transition is not None,
                        },
                    )
                )
        return matches

    async def evidence(self, match: Match, executor: QueryExecutor) -> dict[str, Any]:
        result = await executor.run_select(
            f"SELECT count(*) AS n FROM {quote_qualified_name(match.table)}",
            {},
            max_rows=1,
            timeout_s=15,
        )
        count = int(result.rows[0][0]) if result.rows else 0
        return {"row_count": count, "approximate": False}

    def generate(self, match: Match, evidence: dict[str, Any]) -> dict[str, Any]:
        table = match.table
        entity = _entity_name(table)
        pk = match.extra["pk"]
        status_column = match.extra["status_column"]
        where = " AND ".join(f"{quote_ident(c)} = :{c}" for c in pk)
        sql = (
            f"UPDATE {quote_qualified_name(table)} SET {quote_ident(status_column)} "
            f"= :new_status WHERE {where}"
        )
        params_schema = {
            "type": "object",
            "properties": {
                **{c: {} for c in pk},
                "new_status": {"enum": match.extra["allowed_values"]},
            },
            "required": [*pk, "new_status"],
        }
        return mcp_tool_spec(
            name=f"update_{entity}_status",
            description=f"Updates {entity}.{status_column}; always requires human approval.",
            sql=sql,
            statement_kind="update",
            params_schema=params_schema,
            output_columns=[],
            requires_approval=True,
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables.get(match.table)
        role = meaning.role if meaning is not None else "other"
        impact = ranking.impact_from_count(count=evidence["row_count"], role=role, saturation=1_000)
        confidence = min(
            meaning.confidence if meaning is not None else 0.6, match.extra["rule_confidence"]
        )
        feas = 1.0 if match.extra["has_transition_rule"] else 0.9
        return ranking.combine(impact, confidence, feas)


TEMPLATE = StatusUpdateToolTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "StatusUpdateToolTemplate"]
