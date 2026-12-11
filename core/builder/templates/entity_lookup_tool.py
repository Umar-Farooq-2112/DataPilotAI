"""`entity_lookup_tool` (R3.6, mcp_tool): `get_<entity>` by primary key, an explicit non-PII
column list."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import mcp_tool_spec, quote_ident
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "entity_lookup_tool"


def _entity_name(table: str) -> str:
    return table.rpartition(".")[2]


class EntityLookupToolTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "mcp_tool"
    priority: int = 5

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            pk = km.primary_key(table)
            non_pii = km.non_pii_columns(table)
            if pk and non_pii:
                matches.append(Match(table=table, extra={"pk": list(pk), "non_pii": non_pii}))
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
        non_pii = match.extra["non_pii"]
        select_list = ", ".join(quote_ident(c) for c in non_pii)
        where = " AND ".join(f"{quote_ident(c)} = :{c}" for c in pk)
        sql = f"SELECT {select_list} FROM {quote_qualified_name(table)} WHERE {where}"
        params_schema = {
            "type": "object",
            "properties": {c: {} for c in pk},
            "required": pk,
        }
        return mcp_tool_spec(
            name=f"get_{entity}",
            description=f"Look up one {entity} record by primary key.",
            sql=sql,
            statement_kind="select",
            params_schema=params_schema,
            output_columns=non_pii,
        )

    def score(self, match: Match, evidence: dict[str, Any], km: KnowledgeMap) -> ScoreParts:
        meaning = km.tables.get(match.table)
        role = meaning.role if meaning is not None else "other"
        impact = ranking.impact_from_count(count=evidence["row_count"], role=role, saturation=1_000)
        confidence = meaning.confidence if meaning is not None else 0.6
        feas = ranking.feasibility(approximate=evidence.get("approximate", False))
        return ranking.combine(impact, confidence, feas)


TEMPLATE = EntityLookupToolTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "EntityLookupToolTemplate"]
