"""Default tool generation per table (SPEC-013 R3): `get_<table>`, `list_<table>`, `search_<table>`,
plus the two special, non-templated tools `run_read_query` (opt-in) and `get_write_status` (when
the endpoint has any write tool). Pure functions over already-fetched metadata (`TableSnapshot`,
`KnowledgeMap`); no database or network access - callers (`apps/api/routes/mcp_endpoints.py`)
fetch the schema snapshot and knowledge map through `core/db_gateway`/`core/analyzer` first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import cast

from core.builder.knowledge_map import KnowledgeMap
from core.channels.mcp.tool_spec import (
    MAX_QUERY_TOOL_ROWS,
    ToolSpec,
    is_secret_column_name,
)
from core.connectors.base import ColumnSnapshot, TableSnapshot, quote_qualified_name

TEXT_TYPES = frozenset({"text", "character varying", "varchar", "character", "char", "bpchar"})
MAX_FILTER_COLUMNS = 5
MAX_SEARCH_COLUMNS = 3
LIST_LIMIT_MAX = 100
SEARCH_LIMIT_MAX = 50

# Special, non-templated tools (SPEC-013 R7): their `sql` is a sentinel recognized by
# `core/channels/mcp/execute.py` instead of a real parameterized statement, since neither tool
# runs a fixed SQL template (one takes an ad hoc validated query, the other reads run status).
RUN_READ_QUERY_TOOL = "run_read_query"
GET_WRITE_STATUS_TOOL = "get_write_status"
_DYNAMIC_QUERY_SQL = "-- dynamic: validated per-call, see core/channels/mcp/execute.py"
_WRITE_STATUS_SQL = "-- internal: reads engine run status, see core/channels/mcp/execute.py"


@dataclass(frozen=True)
class GeneratedTool:
    spec: ToolSpec
    warnings: tuple[str, ...] = ()


def _is_text(column: ColumnSnapshot) -> bool:
    return column.data_type.lower() in TEXT_TYPES


def _json_type_for(column: ColumnSnapshot) -> dict[str, object]:
    data_type = column.data_type.lower()
    if data_type in TEXT_TYPES:
        return {"type": "string", "maxLength": 255}
    if data_type in ("integer", "bigint", "smallint"):
        return {"type": "integer", "minimum": -(2**63), "maximum": 2**63 - 1}
    if data_type in ("numeric", "real", "double precision", "decimal"):
        return {"type": "number", "minimum": -1e15, "maximum": 1e15}
    if data_type == "boolean":
        return {"type": "boolean"}
    if data_type == "uuid":
        return {"type": "string", "maxLength": 36}
    return {"type": "string", "maxLength": 255}


def _description(table_name: str, column_name: str, knowledge_map: KnowledgeMap | None) -> str:
    if knowledge_map is not None:
        for meaning in knowledge_map.columns_for(table_name):
            if meaning.column == column_name and meaning.description:
                return meaning.description
    return column_name.replace("_", " ")


def _table_description(table_name: str, knowledge_map: KnowledgeMap | None) -> str:
    if knowledge_map is not None:
        meaning = knowledge_map.tables.get(table_name)
        if meaning is not None and meaning.description:
            return meaning.description
    return table_name.rsplit(".", 1)[-1].replace("_", " ")


def output_columns_for(
    table: TableSnapshot, *, knowledge_map: KnowledgeMap | None
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """R3: PII and secret-named columns excluded by default. Returns (columns, warnings)."""
    all_columns = [c.name for c in table.columns]
    if knowledge_map is None:
        warnings = (
            f"no knowledge map for {table.qualified_name}: PII detection did not run; review "
            "output columns before enabling this tool",
        )
        return tuple(c for c in all_columns if not is_secret_column_name(c)), warnings
    non_pii = set(knowledge_map.non_pii_columns(table.qualified_name))
    known = {c.column for c in knowledge_map.columns_for(table.qualified_name)}
    columns = tuple(
        c for c in all_columns if not is_secret_column_name(c) and (c not in known or c in non_pii)
    )
    return columns, ()


def _filter_columns(table: TableSnapshot) -> tuple[str, ...]:
    pk_columns = set(table.primary_key.columns) if table.primary_key else set()
    fk_columns = {col for fk in table.foreign_keys for col in fk.columns}
    candidates: list[str] = []
    for column in table.columns:
        if column.name in pk_columns or column.name in fk_columns:
            candidates.append(column.name)
        elif column.data_type.lower() == "boolean" or column.name.endswith(("_status", "_code")):
            candidates.append(column.name)
    return tuple(dict.fromkeys(candidates))[:MAX_FILTER_COLUMNS]


def _snake_case(name: str) -> str:
    """`SalesOrderHeader` -> `sales_order_header`: tool names must match `^[a-z][a-z0-9_]{0,63}$`
    and a mixed-case table (AdventureWorks) otherwise produced an invalid name that crashed endpoint
    creation. Capped so `search_` + the name still fits the 64-character limit."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name)
    cleaned = re.sub(r"[^a-z0-9]+", "_", spaced.lower()).strip("_")
    return (cleaned or "table")[:56]


def generate_tools_for_table(
    table: TableSnapshot, *, knowledge_map: KnowledgeMap | None
) -> list[GeneratedTool]:
    tools: list[GeneratedTool] = []
    columns, column_warnings = output_columns_for(table, knowledge_map=knowledge_map)
    if not columns:
        return tools
    table_name = table.qualified_name
    table_sql = quote_qualified_name(table_name)
    short_name = _snake_case(table.name)

    pk_columns = table.primary_key.columns if table.primary_key else ()
    if pk_columns:
        where = " AND ".join(f'"{c}" = :{c}' for c in pk_columns)
        select_cols = ", ".join(f'"{c}"' for c in columns)
        params_schema = _params_schema_for_columns(
            {c.name: c for c in table.columns}, pk_columns
        )
        tools.append(
            GeneratedTool(
                spec=ToolSpec(
                    name=f"get_{short_name}",
                    description=f"Gets one {_table_description(table_name, knowledge_map)} row "
                    f"by primary key.",
                    kind="read",
                    sql=f"SELECT {select_cols} FROM {table_sql} WHERE {where}",
                    params_schema=params_schema,
                    tables=(table_name,),
                    max_rows=1,
                    columns=columns,
                ),
                warnings=column_warnings,
            )
        )

    filter_columns = _filter_columns(table)
    select_cols = ", ".join(f'"{c}"' for c in columns)
    order_by = ", ".join(f'"{c}"' for c in pk_columns) if pk_columns else '"' + columns[0] + '"'
    columns_by_name = {c.name: c for c in table.columns}
    # Every `list_*` tool's optional filter is bindable to NULL (the caller just omits it), and
    # these generated tools run through a named server-side cursor (`PostgresConnector._fetch_rows`
    # names it "dp_read"): reproduced directly against a real Postgres, a NULL-valued parameter
    # used only in an `x IS NULL OR col = x` comparison leaves its type as "unknown" at DECLARE
    # time, which then fails with `psycopg.errors.DatatypeMismatch: type of parameter ... does not
    # match that when preparing the plan (unknown)` -- an uncaught 500 on what should be the most
    # common call shape (any optional filter left out). Casting the parameter to the column's own
    # type removes the ambiguity Postgres can't otherwise resolve.
    list_where = " AND ".join(
        f"(CAST(:{c} AS {columns_by_name[c].data_type}) IS NULL "
        f'OR "{c}" = CAST(:{c} AS {columns_by_name[c].data_type}))'
        for c in filter_columns
    )
    list_sql = f"SELECT {select_cols} FROM {table_sql}"
    if list_where:
        list_sql += f" WHERE {list_where}"
    list_sql += f" ORDER BY {order_by} LIMIT :limit"
    list_params_schema = _params_schema_for_columns(
        {c.name: c for c in table.columns}, filter_columns, optional=True
    )
    list_properties = cast("dict[str, object]", list_params_schema["properties"])
    list_properties["limit"] = {"type": "integer", "minimum": 1, "maximum": LIST_LIMIT_MAX}
    tools.append(
        GeneratedTool(
            spec=ToolSpec(
                name=f"list_{short_name}",
                description=f"Lists {_table_description(table_name, knowledge_map)} rows, "
                f"optionally filtered.",
                kind="read",
                sql=list_sql,
                params_schema=list_params_schema,
                tables=(table_name,),
                max_rows=LIST_LIMIT_MAX,
                columns=columns,
            ),
            warnings=column_warnings,
        )
    )

    text_columns = tuple(c.name for c in table.columns if _is_text(c))[:MAX_SEARCH_COLUMNS]
    if text_columns:
        search_where = " OR ".join(f'"{c}" ILIKE :pattern' for c in text_columns)
        search_sql = (
            f"SELECT {select_cols} FROM {table_sql} WHERE {search_where} "
            f"ORDER BY {order_by} LIMIT :limit"
        )
        tools.append(
            GeneratedTool(
                spec=ToolSpec(
                    name=f"search_{short_name}",
                    description=f"Searches {_table_description(table_name, knowledge_map)} by "
                    f"{', '.join(text_columns)}.",
                    kind="read",
                    sql=search_sql,
                    params_schema={
                        "type": "object",
                        "properties": {
                            "pattern": {"type": "string", "maxLength": 255},
                            "limit": {"type": "integer", "minimum": 1, "maximum": SEARCH_LIMIT_MAX},
                        },
                        "required": ["pattern"],
                        "additionalProperties": False,
                    },
                    tables=(table_name,),
                    max_rows=SEARCH_LIMIT_MAX,
                    columns=columns,
                ),
                warnings=column_warnings,
            )
        )

    return tools


def _params_schema_for_columns(
    columns_by_name: dict[str, ColumnSnapshot],
    names: tuple[str, ...],
    *,
    optional: bool = False,
) -> dict[str, object]:
    properties: dict[str, object] = {}
    for name in names:
        column = columns_by_name.get(name)
        properties[name] = (
            _json_type_for(column) if column else {"type": "string", "maxLength": 255}
        )
    return {
        "type": "object",
        "properties": properties,
        "required": [] if optional else list(names),
        "additionalProperties": False,
    }


def build_query_tool(allowed_tables: tuple[str, ...]) -> ToolSpec:
    """R2's opt-in `run_read_query`: read-only SQL through the validator, scoped to the
    endpoint's own tables. `sql` is a sentinel (see module docstring); the real statement travels
    in the call arguments and is validated per-call by `core/channels/mcp/execute.py`."""
    return ToolSpec(
        name=RUN_READ_QUERY_TOOL,
        description="Runs an ad hoc read-only SQL query, validated and scoped to this "
        "endpoint's tables. Higher risk than the generated tools: review before enabling.",
        kind="read",
        sql=_DYNAMIC_QUERY_SQL,
        params_schema={
            "type": "object",
            "properties": {"sql": {"type": "string", "maxLength": 4000}},
            "required": ["sql"],
            "additionalProperties": False,
        },
        tables=allowed_tables,
        max_rows=MAX_QUERY_TOOL_ROWS,
        columns=(),
    )


def build_write_status_tool() -> ToolSpec:
    """R7: generated whenever the endpoint has at least one write tool."""
    return ToolSpec(
        name=GET_WRITE_STATUS_TOOL,
        description="Reports the status of a previous write tool call by its run id.",
        kind="read",
        sql=_WRITE_STATUS_SQL,
        params_schema={
            "type": "object",
            "properties": {"run_id": {"type": "string", "maxLength": 40}},
            "required": ["run_id"],
            "additionalProperties": False,
        },
        tables=(),
        max_rows=1,
        columns=(),
    )


__all__ = [
    "TEXT_TYPES",
    "RUN_READ_QUERY_TOOL",
    "GET_WRITE_STATUS_TOOL",
    "GeneratedTool",
    "output_columns_for",
    "generate_tools_for_table",
    "build_query_tool",
    "build_write_status_tool",
]
