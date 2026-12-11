"""`entity_search_tool` (R3.8, mcp_tool): text search (`ILIKE`, bound parameter) on up to 3 text
columns, `limit <= 50`."""

from __future__ import annotations

from typing import Any, Literal

from core.analyzer.queries import QueryExecutor
from core.builder import ranking
from core.builder.base import Match, ScoreParts
from core.builder.knowledge_map import KnowledgeMap
from core.builder.spec_helpers import mcp_tool_spec, quote_ident
from core.connectors.base import quote_qualified_name

TEMPLATE_ID = "entity_search_tool"
MAX_SEARCH_COLUMNS = 3
MAX_LIMIT = 50


def _entity_name(table: str) -> str:
    return table.rpartition(".")[2]


class EntitySearchToolTemplate:
    id: str = TEMPLATE_ID
    kind: Literal["agent", "mcp_tool", "workflow"] = "mcp_tool"
    priority: int = 5

    def applies(self, km: KnowledgeMap) -> list[Match]:
        matches = []
        for table in km.tables:
            non_pii = km.non_pii_columns(table)
            if not non_pii:
                continue
            text_columns = [
                c.column for c in km.columns_for(table) if c.semantic_type == "text" and not c.pii
            ][:MAX_SEARCH_COLUMNS]
            if text_columns:
                matches.append(
                    Match(table=table, extra={"non_pii": non_pii, "text_columns": text_columns})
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
        non_pii = match.extra["non_pii"]
        text_columns = match.extra["text_columns"]
        select_list = ", ".join(quote_ident(c) for c in non_pii)
        where = " OR ".join(f"{quote_ident(c)} ILIKE :query" for c in text_columns)
        sql = f"SELECT {select_list} FROM {quote_qualified_name(table)} WHERE {where} LIMIT :limit"
        params_schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "maximum": MAX_LIMIT, "default": 20},
            },
            "required": ["query"],
        }
        return mcp_tool_spec(
            name=f"search_{entity}",
            description=f"Text-search {entity} records across {', '.join(text_columns)}.",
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


TEMPLATE = EntitySearchToolTemplate()

__all__ = ["TEMPLATE", "TEMPLATE_ID", "EntitySearchToolTemplate"]
