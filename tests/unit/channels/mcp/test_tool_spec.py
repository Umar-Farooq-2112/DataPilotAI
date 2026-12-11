"""`ToolSpec` validation (SPEC-013 R2)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from core.channels.mcp.tool_spec import (
    ToolSpec,
    WriteStep,
    is_secret_column_name,
    normalize_params_schema,
    tool_spec_from_scope_entry,
)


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


def test_tool_spec_from_scope_entry_strips_the_tacked_on_warnings_key() -> None:
    """Reproduces a real bug (found calling a generated MCP endpoint end to end): endpoint.scope
    stores a ToolSpec dump plus a "warnings" key for the UI, but ToolSpec forbids extra fields, so
    parsing a stored entry straight back into ToolSpec 500'd every real call with "Extra inputs are
    not permitted"."""
    entry = {
        "name": "get_orders",
        "description": "Gets one order by id.",
        "kind": "read",
        "sql": "SELECT id FROM public.orders WHERE id = :id",
        "params_schema": _schema(id={"type": "integer", "minimum": 0, "maximum": 1000}),
        "tables": ["public.orders"],
        "max_rows": 1,
        "columns": ["id"],
        "write_policy": "always",
        "enabled": True,
        "warnings": ["no knowledge map for public.orders: PII detection did not run"],
    }
    spec = tool_spec_from_scope_entry(entry)
    assert spec.name == "get_orders"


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


_W = "UPDATE public.orders SET status = :status WHERE id = :id"
_STEPS = (WriteStep(sql=_W), WriteStep(sql="DELETE FROM public.notes WHERE id = :id"))


def _write(**kw: Any) -> ToolSpec:
    base: dict[str, Any] = {"name": "t", "description": "x", "kind": "write", "sql": _W}
    return ToolSpec(**{**base, **kw})


def test_steps_on_read_tool_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolSpec(name="t", description="x", kind="read", sql="", steps=_STEPS)


def test_one_step_rejected_use_sql() -> None:
    with pytest.raises(ValidationError):
        _write(sql="", steps=_STEPS[:1])


def test_sql_and_steps_both_set_rejected() -> None:
    with pytest.raises(ValidationError):
        _write(steps=_STEPS)


def test_neither_sql_nor_steps_rejected() -> None:
    with pytest.raises(ValidationError):
        _write(sql="")


def test_statements() -> None:
    assert _write(sql="", steps=_STEPS).statements() == _STEPS
    assert _write().statements() == (WriteStep(sql=_W),)


@pytest.mark.parametrize("policy", ["auto", "always", "auto_if_rows_under:5000"])
def test_policies_accepted(policy: str) -> None:
    _write(write_policy=policy)


@pytest.mark.parametrize("policy", ["auto_if_rows_under:0", "auto_if_rows_under:", "sometimes"])
def test_bad_policy_rejected(policy: str) -> None:
    with pytest.raises(ValidationError):
        _write(write_policy=policy)


def test_stored_scope_without_steps_or_effects_loads() -> None:
    spec = tool_spec_from_scope_entry(
        {
            "name": "update_orders_status",
            "description": "x",
            "kind": "write",
            "sql": _W,
            "params_schema": _schema(),
            "tables": ["public.orders"],
            "max_rows": 50,
            "columns": [],
            "write_policy": "auto_if_rows_under:5",
            "enabled": True,
        }
    )
    assert spec.steps == () and spec.effects is None


def test_max_rows_bounds() -> None:
    with pytest.raises(ValidationError):
        ToolSpec(name="list_orders", description="x", kind="read", sql="SELECT 1", max_rows=501)


@pytest.mark.parametrize(
    "name,expected",
    [
        ("password", True),
        ("api_key", True),
        ("session_token", True),
        ("secret_notes", True),
        ("order_id", False),
        ("status", False),
    ],
)
def test_is_secret_column_name(name: str, expected: bool) -> None:
    assert is_secret_column_name(name) is expected


def test_normalize_params_schema_omitted_required_defaults_to_empty() -> None:
    """Real bug found by the WS7 ablation eval: an omitted `required` key must mean "nothing is
    required" (JSON Schema semantics), not "every property is required" - the old default would
    reject a valid call that simply omits a deliberately-optional filter parameter, exactly what
    `entity_list_tool`/`entity_search_tool` generate today (see docs/research/handoff/WS7.md)."""
    normalized = normalize_params_schema(
        {"properties": {"status": {"type": "string"}, "customer_id": {"type": "integer"}}}
    )
    assert normalized["required"] == []


def test_normalize_params_schema_explicit_required_passed_through() -> None:
    normalized = normalize_params_schema(
        {
            "properties": {"id": {"type": "integer"}, "status": {"type": "string"}},
            "required": ["id"],
        }
    )
    assert normalized["required"] == ["id"]
