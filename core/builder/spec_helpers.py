"""Small, literal builders for workflow-definition dicts (R3), shared by every template in
`core/builder/templates/`. Pure, no I/O: the dicts these return are handed to
`core/workflows/validate.py.validate()` unchanged, so field names must match the real node config
models exactly (`core/blocks/*.py`).
"""

from __future__ import annotations

from typing import Any

SCHEMA_VERSION = 1


def quote_ident(name: str) -> str:
    return f'"{name}"'


def workflow_def(
    *,
    name: str,
    description: str,
    trigger: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "description": description,
        "trigger": trigger,
        "nodes": nodes,
        "edges": edges,
    }


def schedule_trigger(cron: str, timezone: str = "UTC") -> dict[str, Any]:
    return {"type": "schedule", "config": {"cron": cron, "timezone": timezone}}


def manual_trigger(input_schema: dict[str, Any] | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {}
    if input_schema is not None:
        config["input_schema"] = input_schema
    return {"type": "manual", "config": config}


def node(
    node_id: str, node_type: str, config: dict[str, Any], *, version: int = 1
) -> dict[str, Any]:
    return {"id": node_id, "type": node_type, "version": version, "config": config}


def edge(from_: str, to: str, when: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"from": from_, "to": to}
    if when is not None:
        out["when"] = when
    return out


def db_read_node(
    node_id: str,
    sql: str,
    *,
    params: dict[str, Any] | None = None,
    max_rows: int = 500,
    timeout_s: int = 30,
) -> dict[str, Any]:
    return node(
        node_id,
        "db_read",
        {"sql": sql, "params": params or {}, "max_rows": max_rows, "timeout_s": timeout_s},
    )


def db_write_node(
    node_id: str,
    sql: str,
    *,
    params: dict[str, Any] | None = None,
    approval: str = "always",
    expected_max_rows: int | None = None,
) -> dict[str, Any]:
    config: dict[str, Any] = {"sql": sql, "params": params or {}, "approval": approval}
    if expected_max_rows is not None:
        config["expected_max_rows"] = expected_max_rows
    return node(node_id, "db_write", config)


def ai_step_node(
    node_id: str,
    task: str,
    *,
    tier: str = "small",
    inputs: dict[str, str] | None = None,
    output_schema: dict[str, Any] | None = None,
    max_output_tokens: int = 512,
) -> dict[str, Any]:
    config: dict[str, Any] = {"task": task, "tier": tier, "inputs": inputs or {}}
    if output_schema is not None:
        config["output_schema"] = output_schema
    config["max_output_tokens"] = max_output_tokens
    return node(node_id, "ai_step", config)


def notify_node(
    node_id: str, title: str, message: str, *, channel: str = "in_app"
) -> dict[str, Any]:
    return node(node_id, "notify", {"channel": channel, "title": title, "message": message})


def for_each_node(node_id: str, items: str, *, max_items: int = 500) -> dict[str, Any]:
    return node(node_id, "for_each", {"items": items, "max_items": max_items})


def condition_node(node_id: str, expr: str) -> dict[str, Any]:
    return node(node_id, "condition", {"expr": expr})


def transform_node(node_id: str, source: str, operations: list[dict[str, Any]]) -> dict[str, Any]:
    return node(node_id, "transform", {"source": source, "operations": operations})


def mcp_tool_spec(
    *,
    name: str,
    description: str,
    sql: str,
    statement_kind: str,
    params_schema: dict[str, Any],
    output_columns: list[str],
    requires_approval: bool = False,
) -> dict[str, Any]:
    """The stored `spec` for an `mcp_tool` suggestion (R3/R6): consumed by SPEC-013, which owns the
    real MCP tool catalog and execution path. Shaped as a plain, self-contained object (not a
    workflow definition) since a tool is one parameterized query, not a graph."""
    return {
        "name": name,
        "description": description,
        "sql": sql,
        "statement_kind": statement_kind,
        "params_schema": params_schema,
        "output_columns": output_columns,
        "requires_approval": requires_approval,
    }


def sql_validation_workflow(
    sql: str, params: dict[str, Any], *, statement_kind: str
) -> dict[str, Any]:
    """Wraps one SQL statement in a throwaway single-node workflow so an `mcp_tool` template's SQL
    goes through the same `validate()` + `SqlChecker` path as a `db_read`/`db_write` node would
    (R3's "every generated spec must pass validate()"), without forcing the mcp_tool spec itself
    into the workflow schema."""
    read_node = db_read_node("check", sql, params=params) if statement_kind == "select" else None
    write_node = (
        db_write_node("check", sql, params=params) if statement_kind != "select" else None
    )
    the_node = read_node or write_node
    assert the_node is not None
    return workflow_def(
        name="_sql_check",
        description="internal: validates one template's SQL",
        trigger=manual_trigger(),
        nodes=[the_node],
        edges=[],
    )


__all__ = [
    "SCHEMA_VERSION",
    "quote_ident",
    "workflow_def",
    "schedule_trigger",
    "manual_trigger",
    "node",
    "edge",
    "db_read_node",
    "db_write_node",
    "ai_step_node",
    "notify_node",
    "for_each_node",
    "condition_node",
    "transform_node",
    "mcp_tool_spec",
    "sql_validation_workflow",
]
