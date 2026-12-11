"""Default tool generation per table (SPEC-013 R3): get_/list_/search_, PII exclusion."""

from __future__ import annotations

from core.builder.knowledge_map import ColumnMeaning, KnowledgeMap
from core.channels.mcp.generator import (
    build_query_tool,
    build_write_status_tool,
    generate_tools_for_table,
    output_columns_for,
)
from core.connectors.base import ColumnSnapshot, PrimaryKeySnapshot, TableSnapshot


def _column(name: str, data_type: str = "text") -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name, data_type=data_type, nullable=True, has_default=False,
        is_identity=False, is_generated=False,
    )


def _orders_table() -> TableSnapshot:
    return TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(
            _column("order_id", "integer"),
            _column("customer_email", "text"),
            _column("status", "text"),
            _column("notes", "text"),
            _column("api_key", "text"),
        ),
        primary_key=PrimaryKeySnapshot(name="pk_orders", columns=("order_id",)),
    )


def test_output_columns_excludes_secret_named_columns_without_a_knowledge_map() -> None:
    columns, warnings = output_columns_for(_orders_table(), knowledge_map=None)
    assert "api_key" not in columns
    assert "order_id" in columns
    assert warnings  # a warning that PII detection did not run


def test_output_columns_excludes_pii_columns_with_a_knowledge_map() -> None:
    km = KnowledgeMap(
        connection_id="conn_1",
        snapshot_id="snap_1",
        columns={
            "public.orders": [
                ColumnMeaning(
                    table="public.orders", column="customer_email", description="email",
                    semantic_type="email", pii=True, confidence=0.9,
                ),
            ]
        },
    )
    columns, warnings = output_columns_for(_orders_table(), knowledge_map=km)
    assert "customer_email" not in columns
    assert "api_key" not in columns  # secret-name exclusion still applies
    assert "order_id" in columns
    assert warnings == ()


def test_generates_get_list_and_search_tools_for_a_table_with_a_primary_key() -> None:
    tools = generate_tools_for_table(_orders_table(), knowledge_map=None)
    names = {t.spec.name for t in tools}
    assert names == {"get_orders", "list_orders", "search_orders"}
    get_tool = next(t.spec for t in tools if t.spec.name == "get_orders")
    assert get_tool.kind == "read"
    assert get_tool.max_rows == 1
    assert "order_id" in get_tool.params_schema["properties"]
    assert "api_key" not in get_tool.columns


def test_list_tool_casts_its_optional_filter_params_so_a_null_filter_does_not_crash() -> None:
    """Reproduces a real bug found calling the generated `list_orders` tool: with the optional
    `order_id` filter omitted (bound as NULL), the old `(:order_id IS NULL OR "order_id" =
    :order_id)` left that parameter's type ambiguous to Postgres when run through the MCP
    read path's named server-side cursor (`PostgresConnector._fetch_rows`), raising a raw
    `psycopg.errors.DatatypeMismatch: ... does not match that when preparing the plan (unknown)`
    that surfaced as a generic 500. Casting the parameter to the column's own type on both
    occurrences removes the ambiguity (confirmed against a real Postgres)."""
    list_tool = next(
        t.spec
        for t in generate_tools_for_table(_orders_table(), knowledge_map=None)
        if t.spec.name == "list_orders"
    )
    assert "CAST(:order_id AS integer)" in list_tool.sql
    assert ":order_id IS NULL" not in list_tool.sql  # the old, unqualified form must be gone


def test_no_primary_key_skips_the_get_tool() -> None:
    table = _orders_table().model_copy(update={"primary_key": None})
    tools = generate_tools_for_table(table, knowledge_map=None)
    names = {t.spec.name for t in tools}
    assert "get_orders" not in names
    assert "list_orders" in names


def test_query_tool_is_scoped_to_the_given_tables() -> None:
    tool = build_query_tool(("public.orders", "public.customers"))
    assert tool.name == "run_read_query"
    assert set(tool.tables) == {"public.orders", "public.customers"}
    assert tool.max_rows <= 200


def test_write_status_tool_takes_a_run_id() -> None:
    tool = build_write_status_tool()
    assert tool.name == "get_write_status"
    assert "run_id" in tool.params_schema["properties"]


def test_mixed_case_table_names_give_valid_snake_case_tool_names() -> None:
    """Found live creating an endpoint over AdventureWorks (`Department`, `SalesOrderHeader`): the
    raw table name made `get_Department`, which fails `ToolSpec`'s name pattern and 500'd the
    whole endpoint creation."""
    table = TableSnapshot(
        schema_name="HumanResources",
        name="EmployeeDepartmentHistory",
        kind="table",
        columns=(_column("BusinessEntityID", "integer"), _column("ShiftID", "integer")),
        primary_key=PrimaryKeySnapshot(name="pk", columns=("BusinessEntityID",)),
    )
    names = {t.spec.name for t in generate_tools_for_table(table, knowledge_map=None)}
    assert "get_employee_department_history" in names
    assert all(n == n.lower() for n in names)
