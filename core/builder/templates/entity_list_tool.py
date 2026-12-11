"""`entity_list_tool` (R3.7, mcp_tool): `list_<entity>` with filters on up to 5 id/categorical
columns, `limit <= 100`, ordered by primary key."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import mcp_tool_spec, quote_ident
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "entity_list_tool"
MAX_FILTER_COLUMNS = 5
MAX_LIMIT = 100

_FILTERABLE_TYPES = {"id", "status", "category", "boolean"}


def _entity_name(table: str) -> str:
    return table.rpartition(".")[2]


class EntityListToolTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "mcp_tool"
    priority: int = 5

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            pk = km.primary_key(table)
            non_pii = km.non_pii_columns(table)
            if pk is None or not non_pii:
                continue
            filter_columns = [
                c.column
                for c in km.columns_for(table)
                if c.semantic_type in _FILTERABLE_TYPES and not c.pii
            ][:MAX_FILTER_COLUMNS]
            matches.append(
                Match(
                    table=table,
                    extra={"pk": list(pk), "non_pii": non_pii, "filters": filter_columns},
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
        non_pii = match.extra["non_pii"]
        filters = match.extra["filters"]
        select_list = ", ".join(quote_ident(c) for c in non_pii)
        order_by = ", ".join(quote_ident(c) for c in pk)
        where = (
            " AND ".join(f"({quote_ident(c)} = :{c} OR :{c} IS NULL)" for c in filters)
            if filters
            else "true"
        )
        sql = (
            f"SELECT {select_list} FROM {quote_qualified_name(table)} "
            f"WHERE {where} ORDER BY {order_by} LIMIT :limit"
        )
        params_schema = {
            "type": "object",
            "properties": {
                **{c: {"description": "optional filter"} for c in filters},
                "limit": {"type": "integer", "maximum": MAX_LIMIT, "default": 50},
            },
        }
        return mcp_tool_spec(
            name=f"list_{entity}",
            description=f"List {entity} records, optionally filtered, up to {MAX_LIMIT} rows.",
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


TEMPLATE = EntityListToolTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "EntityListToolTemplate"]
