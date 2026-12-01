"""Unit tests for `core/workflows/lint.py` (SPEC-011 R7.4)."""

from typing import Any

from core.workflows.lint import lint_workflow


def _workflow(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    if edges is None:
        edges = [{"from": n["id"], "to": nodes[i + 1]["id"]} for i, n in enumerate(nodes[:-1])]
    return {
        "schema_version": 1,
        "name": "test",
        "trigger": {"type": "manual", "config": {}},
        "nodes": nodes,
        "edges": edges,
    }


def test_write_without_where_is_flagged() -> None:
    workflow = _workflow(
        [
            {
                "id": "w",
                "type": "db_write",
                "version": 1,
                "config": {"sql": "UPDATE public.orders SET status = 'x'", "approval": "always"},
            }
        ]
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "write_without_where" in codes


def test_write_with_where_is_not_flagged() -> None:
    workflow = _workflow(
        [
            {
                "id": "w",
                "type": "db_write",
                "version": 1,
                "config": {
                    "sql": "UPDATE public.orders SET status = 'x' WHERE id = :id",
                    "approval": "always",
                },
            }
        ]
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "write_without_where" not in codes


def test_insert_never_needs_a_where_clause() -> None:
    workflow = _workflow(
        [
            {
                "id": "w",
                "type": "db_write",
                "version": 1,
                "config": {
                    "sql": "INSERT INTO public.orders (id) VALUES (:id)",
                    "approval": "always",
                },
            }
        ]
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "write_without_where" not in codes


def test_auto_approval_requested_is_flagged() -> None:
    workflow = _workflow(
        [
            {
                "id": "w",
                "type": "db_write",
                "version": 1,
                "config": {
                    "sql": "UPDATE public.orders SET status = 'x' WHERE id = :id",
                    "approval": "auto",
                },
            }
        ]
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "auto_approval_requested" in codes


def _loop_node(max_items: int) -> dict[str, Any]:
    return {
        "id": "l",
        "type": "for_each",
        "version": 1,
        "config": {"items": "trigger.rows", "max_items": max_items},
    }


def test_large_loop_is_flagged() -> None:
    workflow = _workflow([_loop_node(500)])
    codes = [i.code for i in lint_workflow(workflow)]
    assert "large_loop" in codes


def test_small_loop_is_not_flagged() -> None:
    workflow = _workflow([_loop_node(50)])
    codes = [i.code for i in lint_workflow(workflow)]
    assert "large_loop" not in codes


def test_pii_column_flowing_into_ai_step_is_flagged() -> None:
    workflow = _workflow(
        [
            {
                "id": "find",
                "type": "db_read",
                "version": 1,
                "config": {"sql": "SELECT email FROM public.customers", "params": {}},
            },
            {
                "id": "ai",
                "type": "ai_step",
                "version": 1,
                "config": {"task": "summarize", "inputs": {"data": "find.rows"}},
            },
        ],
        edges=[{"from": "find", "to": "ai"}],
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "pii_to_model" in codes


def test_non_pii_column_is_not_flagged() -> None:
    workflow = _workflow(
        [
            {
                "id": "find",
                "type": "db_read",
                "version": 1,
                "config": {"sql": "SELECT total FROM public.orders", "params": {}},
            },
            {
                "id": "ai",
                "type": "ai_step",
                "version": 1,
                "config": {"task": "summarize", "inputs": {"data": "find.rows"}},
            },
        ],
        edges=[{"from": "find", "to": "ai"}],
    )
    codes = [i.code for i in lint_workflow(workflow)]
    assert "pii_to_model" not in codes


def test_invalid_shape_returns_no_issues() -> None:
    assert lint_workflow({"not": "a workflow"}) == []
