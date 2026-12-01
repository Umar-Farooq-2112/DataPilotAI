"""`ToolSpec` validation (SPEC-013 R2)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from core.channels.mcp.tool_spec import ToolSpec, is_secret_column_name


def _schema(**properties: dict[str, object]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def test_valid_read_tool() -> None:
    tool = ToolSpec(
        name="get_orders",
        description="Gets one order by id.",
        kind="read",
        sql="SELECT id FROM public.orders WHERE id = :id",
        params_schema=_schema(id={"type": "integer", "minimum": 0, "maximum": 1000}),
        tables=("public.orders",),
        columns=("id",),
    )
    assert tool.max_rows == 50
    assert tool.enabled is True


@pytest.mark.parametrize("name", ["Get_Orders", "1get", "get-orders", "a" * 65])
def test_invalid_names_rejected(name: str) -> None:
    with pytest.raises(ValidationError):
        ToolSpec(name=name, description="x", kind="read", sql="SELECT 1")


def test_params_schema_must_set_additional_properties_false() -> None:
    with pytest.raises(ValidationError, match="additionalProperties"):
        ToolSpec(
            name="get_orders",
            description="x",
            kind="read",
            sql="SELECT 1",
            params_schema={"type": "object", "properties": {}},
        )


def test_params_schema_string_property_needs_max_length() -> None:
    with pytest.raises(ValidationError, match="maxLength"):
        ToolSpec(
            name="search_orders",
            description="x",
            kind="read",
            sql="SELECT 1",
            params_schema=_schema(pattern={"type": "string"}),
        )


def test_params_schema_numeric_property_needs_bounds() -> None:
    with pytest.raises(ValidationError, match="minimum/maximum"):
        ToolSpec(
            name="list_orders",
            description="x",
            kind="read",
            sql="SELECT 1",
            params_schema=_schema(limit={"type": "integer"}),
        )


def test_write_policy_auto_if_rows_under_caps_at_ten() -> None:
    with pytest.raises(ValidationError):
        ToolSpec(
            name="update_orders_status",
            description="x",
            kind="write",
            sql="UPDATE public.orders SET status = :status WHERE id = :id",
            write_policy="auto_if_rows_under:11",
        )
    ToolSpec(
        name="update_orders_status",
        description="x",
        kind="write",
        sql="UPDATE public.orders SET status = :status WHERE id = :id",
        write_policy="auto_if_rows_under:10",
    )


def test_max_rows_bounds() -> None:
    with pytest.raises(ValidationError):
        ToolSpec(name="list_orders", description="x", kind="read", sql="SELECT 1", max_rows=501)


@pytest.mark.parametrize(
    "name,expected",
    [("password", True), ("api_key", True), ("session_token", True), ("secret_notes", True),
     ("order_id", False), ("status", False)],
)
def test_is_secret_column_name(name: str, expected: bool) -> None:
    assert is_secret_column_name(name) is expected
