from __future__ import annotations

from core.channels.mcp.execute import (
    StepRow,
    build_write_run_definition,
    effects_summary,
    summarize_write_run,
)
from core.channels.mcp.tool_spec import StepRef, ToolEffects, ToolSpec, WriteStep

_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "maxLength": 20},
        "qty": {"type": "integer", "minimum": 0},
    },
    "required": [],
    "additionalProperties": False,
}


def _single() -> ToolSpec:
    return ToolSpec(
        name="upd",
        description="d",
        kind="write",
        sql="UPDATE public.orders SET status = :status",
        params_schema=_SCHEMA,
        tables=("public.orders",),
    )


def _parent_child() -> ToolSpec:
    return ToolSpec(
        name="mk",
        description="d",
        kind="write",
        params_schema=_SCHEMA,
        tables=("public.orders", "public.order_lines"),
        steps=(
            WriteStep(sql="INSERT INTO public.orders (status) VALUES (:status) RETURNING id"),
            WriteStep(
                sql="INSERT INTO public.order_lines (order_id, qty) VALUES (:order_id, :qty)",
                refs={"order_id": StepRef(step=1, column="id")},
            ),
        ),
    )


def test_single_statement_definition_is_unchanged() -> None:
    d = build_write_run_definition(_single(), {"status": "x"})
    assert [n["id"] for n in d["nodes"]] == ["write"] and d["edges"] == []
    assert d["nodes"][0]["config"]["params"] == {"status": "x"}
    assert "param_refs" not in d["nodes"][0]["config"]


def test_multi_statement_definition_chains_nodes_and_splits_params() -> None:
    d = build_write_run_definition(_parent_child(), {"status": "new", "qty": 2})
    assert [n["id"] for n in d["nodes"]] == ["write_1", "write_2"]
    assert d["edges"] == [{"from": "write_1", "to": "write_2"}]
    assert d["nodes"][0]["config"]["params"] == {"status": "new"}
    assert d["nodes"][1]["config"]["params"] == {"qty": 2}
    assert d["nodes"][1]["config"]["param_refs"] == {
        "order_id": {"node": "write_1", "column": "id"}
    }


def test_multi_statement_omitted_argument_is_left_out_not_sent_as_null() -> None:
    # A missing argument must reach the validator as missing (parameter_mismatch), exactly like a
    # single-statement tool, never as a NULL write.
    d = build_write_run_definition(_parent_child(), {"status": "new"})
    assert d["nodes"][1]["config"]["params"] == {}


def _row(i: int, status: str, rows: int | None = None, ref: str | None = None) -> StepRow:
    out = {"affected_rows": rows} if rows is not None else None
    return StepRow(f"write_{i}", status, out, "approval" if ref else None, ref)


def test_summary_all_applied_totals_rows() -> None:
    r = summarize_write_run(
        "succeeded", None, None, [_row(1, "succeeded", 1), _row(2, "succeeded", 3)], 2, "run_1"
    )
    assert (r.status, r.affected_rows) == ("applied", 4)
    assert [s.affected_rows for s in r.steps] == [1, 3]


def test_summary_blocked_at_statement_2_says_statement_1_applied() -> None:
    r = summarize_write_run(
        "failed",
        "too many rows",
        "policy_blocked",
        [_row(1, "succeeded", 1), _row(2, "failed")],
        2,
        "run_1",
    )
    assert r.status == "blocked"
    assert r.message == (
        "statement 2 of 2 was not applied (too many rows); statements 1-1 were applied and "
        "were not rolled back - undo them from run run_1"
    )
    assert r.affected_rows == 1


def test_summary_blocked_at_statement_1_drops_second_clause() -> None:
    r = summarize_write_run("failed", "nope", "policy_blocked", [_row(1, "failed")], 2, "run_1")
    assert r.message == "statement 1 of 2 was not applied (nope)"


def test_summary_pending_at_statement_2_names_it() -> None:
    r = summarize_write_run(
        "waiting_approval",
        None,
        None,
        [_row(1, "succeeded", 1), _row(2, "suspended", None, "appr_1")],
        2,
        "run_1",
    )
    assert (r.status, r.approval_id) == ("pending_approval", "appr_1")
    assert r.message == "statement 2 of 2 awaits approval in the Datapilot UI"


def test_single_statement_summary_keeps_todays_shape() -> None:
    r = summarize_write_run("succeeded", None, None, [_row(1, "succeeded", 2)], 1, "run_1")
    assert (r.status, r.affected_rows, r.steps) == ("applied", 2, ())
    b = summarize_write_run("failed", "x", "policy_blocked", [], 1, "run_1")
    assert (b.status, b.reasons, b.message) == ("blocked", ("x",), None)


def test_effects_summary_text() -> None:
    e = ToolEffects(
        kinds=("delete",),
        tables_written=("public.a", "public.b"),
        multi_statement=True,
        multi_row=True,
        cascades_to=("public.order_lines",),
        undo="partial",
    )
    assert effects_summary(e) == (
        "[effects: deletes; many rows; 2 tables; may cascade into public.order_lines; undo partial]"
    )
    assert effects_summary(None) == ""


def test_stored_old_tool_is_listed_and_dispatched_as_before() -> None:
    from apps.mcp.dispatch import _build_tool_types

    t = _build_tool_types((_single(),))[0]
    assert t.description == "d"


def test_summary_blocked_carries_the_runs_error_code() -> None:
    rows = [_row(1, "failed")]
    multi = summarize_write_run("failed", "nope", "policy_blocked", rows, 2, "run_1")
    single = summarize_write_run("failed", "nope", "policy_blocked", rows, 1, "run_1")
    assert multi.error_code == single.error_code == "policy_blocked"
