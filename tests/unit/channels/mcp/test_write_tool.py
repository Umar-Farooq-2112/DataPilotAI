"""Shared write-tool validator and computed effect flags (SPEC-022 R1, R2, R4)."""

from __future__ import annotations

from typing import Any

import pytest

from core.channels.mcp.tool_spec import StepRef, ToolEffects, WriteStep
from core.channels.mcp.write_tool import ValidatedWriteTool, validate_write_tool
from core.connectors.base import (
    ColumnSnapshot,
    ForeignKeySnapshot,
    PrimaryKeySnapshot,
    TableSnapshot,
)
from core.db_gateway.validator import SqlRejected


def _col(name: str) -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type="integer",
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def _table(
    name: str, cols: tuple[str, ...], fks: tuple[ForeignKeySnapshot, ...] = ()
) -> TableSnapshot:
    return TableSnapshot(
        schema_name="public",
        name=name,
        kind="table",
        columns=tuple(_col(c) for c in cols),
        primary_key=PrimaryKeySnapshot(name=f"{name}_pk", columns=("id",)),
        foreign_keys=fks,
    )


def _fk(on_delete: Any) -> tuple[ForeignKeySnapshot, ...]:
    return (
        ForeignKeySnapshot(
            name="fk",
            columns=("order_id",),
            referenced_schema="public",
            referenced_table="orders",
            referenced_columns=("id",),
            on_delete=on_delete,
        ),
    )


def _tables(on_delete: Any = "cascade") -> dict[str, TableSnapshot]:
    return {
        "public.orders": _table("orders", ("id", "status")),
        "public.order_lines": _table("order_lines", ("id", "order_id", "qty"), _fk(on_delete)),
        "public.notes": _table("notes", ("id", "order_id"), _fk("no_action")),
    }


_WRITABLE = {
    "public.orders": ("id",),
    "public.order_lines": ("id",),
    "public.notes": ("id",),
}
_READABLE = frozenset(_WRITABLE)


def _schema(*names: str) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {n: {"type": "string", "maxLength": 20} for n in names},
        "required": list(names),
        "additionalProperties": False,
    }


def _run(
    steps: list[WriteStep] | None = None,
    sql: str = "",
    props: tuple[str, ...] = (),
    max_steps: int = 20,
    on_delete: Any = "cascade",
) -> ValidatedWriteTool:
    return validate_write_tool(
        sql=sql,
        steps=steps or [],
        params_schema=_schema(*props),
        writable_tables=_WRITABLE,
        readable_tables=_READABLE,
        tables_by_name=_tables(on_delete),
        max_steps=max_steps,
    )


_PARENT = WriteStep(sql="INSERT INTO public.orders (status) VALUES (:status)")
_CHILD_SQL = "INSERT INTO public.order_lines (order_id, qty) VALUES (:order_id, :qty)"


def _child(step: int = 1, column: str = "id") -> WriteStep:
    return WriteStep(sql=_CHILD_SQL, refs={"order_id": StepRef(step=step, column=column)})


def test_parent_then_child_with_ref_validates_and_reports_effects() -> None:
    r = _run([_PARENT, _child()], props=("status", "qty"))
    assert r.effects.kinds == ("insert",)
    assert r.effects.multi_statement and not r.effects.multi_row
    assert r.tables == ("public.order_lines", "public.orders")


def test_ref_to_same_or_later_step_is_rejected() -> None:
    with pytest.raises(SqlRejected) as e:
        _run([_PARENT, _child(step=2)], props=("status", "qty"))
    assert e.value.code == "invalid_step_reference"
    assert e.value.message.startswith("statement 2: ")


def test_ref_column_not_a_primary_key_is_rejected() -> None:
    with pytest.raises(SqlRejected) as e:
        _run([_PARENT, _child(column="status")], props=("status", "qty"))
    assert e.value.code == "invalid_step_reference"


def test_ref_name_equal_to_a_property_is_rejected() -> None:
    with pytest.raises(SqlRejected) as e:
        _run([_PARENT, _child()], props=("status", "qty", "order_id"))
    assert e.value.code == "invalid_step_reference"


def test_placeholder_neither_property_nor_ref_is_rejected() -> None:
    with pytest.raises(SqlRejected) as e:
        _run([_PARENT, _child()], props=("status",))
    assert e.value.code == "parameter_mismatch"
    assert e.value.message.startswith("statement 2: ")


def test_unused_property_is_rejected() -> None:
    with pytest.raises(SqlRejected) as e:
        _run([_PARENT, _child()], props=("status", "qty", "extra"))
    assert e.value.code == "parameter_mismatch"
    assert "extra" in e.value.message


def test_same_property_used_by_two_statements_is_fine() -> None:
    steps = [
        WriteStep(sql="UPDATE public.orders SET status = :s WHERE id = :id"),
        WriteStep(sql="DELETE FROM public.notes WHERE id = :id"),
    ]
    _run(steps, props=("s", "id"))


def test_more_than_max_steps_is_rejected() -> None:
    steps = [WriteStep(sql="DELETE FROM public.notes WHERE id = :id")] * 4
    with pytest.raises(SqlRejected) as e:
        _run(steps, props=("id",), max_steps=3)
    assert e.value.code == "too_many_steps"


def test_delete_by_primary_key_is_single_row() -> None:
    r = _run(sql="DELETE FROM public.notes WHERE id = :id", props=("id",))
    assert r.effects.kinds == ("delete",) and not r.effects.multi_row


def test_delete_by_non_key_column_is_multi_row() -> None:
    r = _run(sql="DELETE FROM public.notes WHERE order_id = :id", props=("id",))
    assert r.effects.multi_row


def test_or_in_where_is_multi_row() -> None:
    r = _run(sql="DELETE FROM public.notes WHERE id = :id OR order_id = :id", props=("id",))
    assert r.effects.multi_row


def test_delete_from_cascade_parent_lists_child() -> None:
    r = _run(sql="DELETE FROM public.orders WHERE id = :id", props=("id",))
    assert r.effects.cascades_to == ("public.order_lines",)


def test_delete_from_no_action_parent_has_no_cascade() -> None:
    r = _run(sql="DELETE FROM public.orders WHERE id = :id", props=("id",), on_delete="no_action")
    assert r.effects.cascades_to == ()


def test_unknown_on_delete_rule_is_not_reported_as_cascade() -> None:
    r = _run(sql="DELETE FROM public.orders WHERE id = :id", props=("id",), on_delete=None)
    assert r.effects.cascades_to == ()


def test_self_referencing_cascade_lists_the_table() -> None:
    self_fk = ForeignKeySnapshot(
        name="fk_parent",
        columns=("parent_id",),
        referenced_schema="public",
        referenced_table="notes",
        referenced_columns=("id",),
        on_delete="cascade",
    )
    tables = _tables("no_action") | {
        "public.notes": _table("notes", ("id", "order_id", "parent_id"), (self_fk,))
    }
    r = validate_write_tool(
        sql="DELETE FROM public.notes WHERE id = :id",
        steps=[],
        params_schema=_schema("id"),
        writable_tables=_WRITABLE,
        readable_tables=_READABLE,
        tables_by_name=tables,
        max_steps=20,
    )
    assert r.effects.cascades_to == ("public.notes",)


def test_single_statement_write_tool_gets_effects_too() -> None:
    r = _run(sql="UPDATE public.orders SET status = :s WHERE id = :id", props=("s", "id"))
    assert r.effects.kinds == ("update",)
    assert r.effects.tables_written == ("public.orders",)
    assert not r.effects.multi_statement and not r.effects.multi_row


def test_unparseable_statement_is_a_clean_rejection() -> None:
    steps = [_PARENT, WriteStep(sql="INSERT INTO (")]
    with pytest.raises(SqlRejected) as e:
        _run(steps, props=("status",))
    assert e.value.code == "forbidden_statement"
    assert e.value.message.startswith("statement 2:")


def test_legacy_stored_effects_with_undo_key_still_load() -> None:
    e = ToolEffects.model_validate(
        {
            "kinds": ["delete"],
            "tables_written": ["public.a"],
            "multi_statement": False,
            "multi_row": False,
            "cascades_to": [],
            "undo": "partial",
        }
    )
    assert not hasattr(e, "undo")
