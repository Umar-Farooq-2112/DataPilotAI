"""The workflow validator (R7): `validate(definition, *, sql_checker=None) -> ValidationReport`.

Collects every issue (not just the first) and is deterministic. This module must not import
`core/db_gateway` or `core/llm_gateway` (R3/AC16): the default `SqlChecker` only parses SQL with
`sqlglot` and checks statement kind; SPEC-007/SPEC-011 inject the DB gateway's validator (with
`allowed_tables`) through the same `SqlChecker` protocol.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from pydantic import ValidationError

from core.blocks.base import SqlChecker, SqlCheckResult
from core.blocks.registry import NODE_REGISTRY, get_node
from core.blocks.types import is_path_ref
from core.workflows import expressions, templates
from core.workflows.expressions import Path as PathAst
from core.workflows.expressions import Scope
from core.workflows.schema import (
    MAX_EDGES,
    MAX_JSON_BYTES,
    MAX_NODES,
    EdgeEntry,
    NodeEntry,
    WorkflowDefinition,
)

# Fields whose value is a bare path (R6).
PATH_FIELDS: dict[str, list[str]] = {
    "for_each": ["items"],
    "transform": ["source"],
    "decide": ["input"],
}
# ai_step.inputs is a map name -> path; handled separately.
TEMPLATE_FIELDS: dict[str, list[str]] = {
    "notify": ["title", "message"],
    "approval": ["message"],
    "ai_step": ["task"],
}
EXPR_FIELDS: dict[str, list[str]] = {
    "condition": ["expr"],
}


@dataclass(frozen=True)
class Issue:
    path: str
    code: str
    message: str


@dataclass
class ValidationReport:
    valid: bool
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)


class DefaultSqlChecker:
    """Parses with `sqlglot` and checks statement kind only (R4); no table allow-list."""

    async def check(self, sql: str, *, allowed_kinds: tuple[str, ...]) -> SqlCheckResult:
        try:
            statements = [s for s in sqlglot.parse(sql, read="postgres") if s is not None]
        except Exception as exc:  # sqlglot raises various parser errors
            return SqlCheckResult(ok=False, message=f"could not parse SQL: {exc}")
        if len(statements) != 1:
            return SqlCheckResult(ok=False, message="exactly one SQL statement is required")
        kind = _statement_kind(statements[0])
        if kind is None:
            return SqlCheckResult(ok=False, message="unsupported or unrecognized SQL statement")
        if kind not in allowed_kinds:
            return SqlCheckResult(
                ok=False, message=f"{kind.upper()} is not allowed here (allowed: {allowed_kinds})"
            )
        return SqlCheckResult(ok=True)


def _statement_kind(stmt: Any) -> str | None:
    name = type(stmt).__name__.lower()
    if name == "select":
        return "select"
    if name == "update":
        return "update"
    if name == "insert":
        return "insert"
    return None  # delete, create, drop, alter, etc. are all rejected


async def validate(
    definition: dict[str, Any], *, sql_checker: SqlChecker | None = None
) -> ValidationReport:
    checker = sql_checker or DefaultSqlChecker()
    errors: list[Issue] = []
    warnings: list[Issue] = []

    raw_size = len(json.dumps(definition, separators=(",", ":")).encode("utf-8"))
    if raw_size > MAX_JSON_BYTES:
        errors.append(
            Issue("", "limit_exceeded", f"workflow JSON is {raw_size} bytes (max {MAX_JSON_BYTES})")
        )

    try:
        workflow = WorkflowDefinition.model_validate(definition)
    except ValidationError as exc:
        for err in exc.errors():
            errors.append(Issue(_json_pointer(err["loc"]), "schema_error", err["msg"]))
        return ValidationReport(valid=False, errors=errors, warnings=warnings)

    if len(workflow.nodes) > MAX_NODES:
        errors.append(
            Issue("/nodes", "limit_exceeded", f"{len(workflow.nodes)} nodes (max {MAX_NODES})")
        )
    if len(workflow.edges) > MAX_EDGES:
        errors.append(
            Issue("/edges", "limit_exceeded", f"{len(workflow.edges)} edges (max {MAX_EDGES})")
        )

    _check_expression_lengths(workflow, errors)

    id_to_node: dict[str, NodeEntry] = {}
    id_to_index: dict[str, int] = {}
    for i, node in enumerate(workflow.nodes):
        if node.id in id_to_node:
            errors.append(
                Issue(f"/nodes/{i}/id", "duplicate_node_id", f"duplicate node id {node.id!r}")
            )
            continue
        id_to_node[node.id] = node
        id_to_index[node.id] = i

    node_specs: dict[str, Any] = {}
    for node in id_to_node.values():
        i = id_to_index[node.id]
        has_any_version = any(
            t == node.type and not s.internal for (t, _v), s in NODE_REGISTRY.items()
        )
        spec = get_node(node.type, node.version)
        if spec is not None and spec.internal:
            # SPEC-007 R14: internal nodes (platform-built workflows only) are rejected the same
            # way an unregistered type would be, in an ordinary user workflow.
            spec = None
        if spec is None and not has_any_version:
            errors.append(
                Issue(f"/nodes/{i}/type", "unknown_node_type", f"unknown node type {node.type!r}")
            )
            continue
        if spec is None:
            errors.append(
                Issue(
                    f"/nodes/{i}/version",
                    "unsupported_version",
                    f"node type {node.type!r} has no version {node.version}",
                )
            )
            continue
        node_specs[node.id] = spec
        try:
            spec.config_model.model_validate(node.config)
        except ValidationError as exc:
            for err in exc.errors():
                pointer = f"/nodes/{i}/config" + _json_pointer(err["loc"])
                errors.append(Issue(pointer, "schema_error", err["msg"]))

    trigger_spec = get_node(workflow.trigger.type, 1)
    if trigger_spec is None:  # pragma: no cover - both trigger types are always registered
        errors.append(
            Issue(
                "/trigger/type",
                "unknown_node_type",
                f"unknown trigger type {workflow.trigger.type!r}",
            )
        )
    else:
        try:
            trigger_spec.config_model.model_validate(workflow.trigger.config)
        except ValidationError as exc:
            for err in exc.errors():
                pointer = "/trigger/config" + _json_pointer(err["loc"])
                code = "schema_error"
                if workflow.trigger.type == "schedule" and err["loc"][:1] == ("cron",):
                    code = "invalid_cron"
                elif workflow.trigger.type == "schedule" and err["loc"][:1] == ("timezone",):
                    code = "invalid_timezone"
                errors.append(Issue(pointer, code, err["msg"]))

    # Edge structural checks (R2).
    parent_of: dict[str, tuple[str, str | None]] = {}
    outgoing: dict[str, list[tuple[int, EdgeEntry]]] = {}
    incoming_count: dict[str, int] = {node_id: 0 for node_id in id_to_node}
    for j, edge in enumerate(workflow.edges):
        from_ok = edge.from_ in id_to_node
        to_ok = edge.to in id_to_node
        if not from_ok:
            errors.append(
                Issue(f"/edges/{j}/from", "unknown_edge_target", f"unknown node id {edge.from_!r}")
            )
        if not to_ok:
            errors.append(
                Issue(f"/edges/{j}/to", "unknown_edge_target", f"unknown node id {edge.to!r}")
            )
        if not (from_ok and to_ok):
            continue
        incoming_count[edge.to] = incoming_count.get(edge.to, 0) + 1
        outgoing.setdefault(edge.from_, []).append((j, edge))
        # last writer wins for parent_of, used only for ancestor/scope walks; incoming_count is the
        # source of truth for the in-degree rule.
        parent_of[edge.to] = (edge.from_, edge.when)

    for node_id, count in incoming_count.items():
        if count > 1:
            i = id_to_index[node_id]
            errors.append(
                Issue(
                    f"/nodes/{i}",
                    "too_many_incoming_edges",
                    f"node {node_id!r} has {count} incoming edges",
                )
            )

    for from_id in id_to_node:
        edges_from = outgoing.get(from_id, [])
        spec = node_specs.get(from_id)
        kind = spec.type if spec is not None else None
        allowed: set[str | None]
        require_any_of: tuple[str, ...]
        require_all: tuple[str, ...]
        if kind == "condition":
            allowed, require_any_of, require_all = {"true", "false"}, ("true", "false"), ()
        elif kind == "for_each":
            allowed, require_any_of, require_all = {"each", "done"}, (), ("each",)
        else:
            allowed, require_any_of, require_all = {None}, (), ()
        max_per_when = 1
        groups: dict[str | None, list[tuple[int, EdgeEntry]]] = {}
        for j, edge in edges_from:
            groups.setdefault(edge.when, []).append((j, edge))
        for when_value, group in groups.items():
            if when_value not in allowed:
                for j, _edge in group:
                    errors.append(
                        Issue(
                            f"/edges/{j}/when",
                            "invalid_edge_condition",
                            f"{when_value!r} is not valid from a {kind or 'normal'} node",
                        )
                    )
            elif len(group) > max_per_when:
                for j, _edge in group[max_per_when:]:
                    errors.append(
                        Issue(
                            f"/edges/{j}/when",
                            "invalid_edge_condition",
                            f"more than one outgoing edge with when={when_value!r}",
                        )
                    )
        if require_any_of and not any(opt in groups for opt in require_any_of):
            i = id_to_index[from_id]
            errors.append(
                Issue(
                    f"/nodes/{i}",
                    "missing_branch",
                    f"node {from_id!r} needs an outgoing edge for at least one of {require_any_of}",
                )
            )
        for req in require_all:
            if req not in groups:
                i = id_to_index[from_id]
                errors.append(
                    Issue(
                        f"/nodes/{i}",
                        "missing_branch",
                        f"node {from_id!r} needs an outgoing edge with when={req!r}",
                    )
                )

    start_nodes = [node_id for node_id in id_to_node if incoming_count.get(node_id, 0) == 0]
    if not start_nodes:
        errors.append(Issue("", "no_start_node", "the workflow has no start node"))
    elif len(start_nodes) > 1:
        for node_id in start_nodes[1:]:
            i = id_to_index[node_id]
            errors.append(
                Issue(
                    f"/nodes/{i}", "multiple_start_nodes", f"node {node_id!r} has no incoming edge"
                )
            )

    # Cycle detection (DFS over all nodes, including self-loops).
    visiting: set[str] = set()
    visited: set[str] = set()
    cycle_reported: set[str] = set()

    def visit(node_id: str) -> None:
        if node_id in visited:
            return
        visiting.add(node_id)
        for _j, edge in outgoing.get(node_id, []):
            if edge.to in visiting and edge.to not in cycle_reported:
                i = id_to_index[node_id]
                errors.append(Issue(f"/nodes/{i}", "cycle", f"cycle detected through {edge.to!r}"))
                cycle_reported.add(edge.to)
            elif edge.to not in visited:
                visit(edge.to)
        visiting.discard(node_id)
        visited.add(node_id)

    for node_id in id_to_node:
        visit(node_id)

    # Reachability: BFS from every start node (in-degree 0). A node with in-degree >= 1 that is not
    # reached this way belongs to a component with no start node of its own (for example a cycle
    # disconnected from the main tree) and is reported as unreachable rather than as a second start
    # node, which only applies to in-degree-0 nodes.
    reached: set[str] = set()
    stack = list(start_nodes)
    while stack:
        current = stack.pop()
        if current in reached:
            continue
        reached.add(current)
        for _j, edge in outgoing.get(current, []):
            if edge.to not in reached:
                stack.append(edge.to)
    for node_id in id_to_node:
        if node_id not in reached:
            i = id_to_index[node_id]
            errors.append(
                Issue(
                    f"/nodes/{i}",
                    "unreachable_node",
                    f"node {node_id!r} is not reachable from any start node",
                )
            )

    # Scope analysis (R6) + expressions/paths/templates + SQL checks. Only meaningful once a node
    # has a known spec (config already structurally valid against it, best-effort otherwise).
    trigger_fields: frozenset[str] = (
        frozenset(trigger_spec.output_model.model_fields.keys())
        if trigger_spec is not None
        else frozenset()
    )

    def build_scope(node_id: str) -> Scope:
        roots: dict[str, frozenset[str] | None] = {"trigger": trigger_fields}
        current = node_id
        seen = {node_id}
        while current in parent_of:
            ancestor_id, when = parent_of[current]
            if ancestor_id in seen:
                break  # a cycle (already reported separately); stop walking ancestors
            seen.add(ancestor_id)
            ancestor_spec = node_specs.get(ancestor_id)
            node_entry = id_to_node.get(ancestor_id)
            if (
                ancestor_spec is not None
                and node_entry is not None
                and node_entry.type == "for_each"
                and when == "each"
            ):
                roots[ancestor_id] = frozenset({"item", "index"})
            elif ancestor_spec is not None:
                roots[ancestor_id] = frozenset(ancestor_spec.output_model.model_fields.keys())
            else:
                roots[ancestor_id] = None
            current = ancestor_id
        return Scope(roots=roots)

    # SPEC-007 R4: nested `for_each` is an engine v1 limitation. A `for_each` node is "nested"
    # when it is itself inside another `for_each`'s "each" body, i.e. some ancestor reached via an
    # "each" edge is also a `for_each` node.
    for node in id_to_node.values():
        if node.type != "for_each":
            continue
        current = node.id
        seen = {node.id}
        while current in parent_of:
            ancestor_id, when = parent_of[current]
            if ancestor_id in seen:
                break
            seen.add(ancestor_id)
            ancestor_entry = id_to_node.get(ancestor_id)
            if ancestor_entry is not None and ancestor_entry.type == "for_each" and when == "each":
                i = id_to_index[node.id]
                errors.append(
                    Issue(
                        f"/nodes/{i}",
                        "nested_for_each",
                        f"node {node.id!r} is a for_each nested inside for_each {ancestor_id!r}; "
                        "nested loops are not supported",
                    )
                )
                break
            current = ancestor_id

    for node in id_to_node.values():
        spec = node_specs.get(node.id)
        if spec is None:
            continue
        i = id_to_index[node.id]
        scope = build_scope(node.id)

        for fname in EXPR_FIELDS.get(node.type, []):
            value = node.config.get(fname)
            if not isinstance(value, str):
                continue
            pointer = f"/nodes/{i}/config/{fname}"
            try:
                ast = expressions.parse(value)
            except expressions.ExpressionSyntaxError as exc:
                errors.append(Issue(pointer, "bad_expression", str(exc)))
                continue
            for issue in expressions.check(ast, scope):
                errors.append(Issue(pointer, _map_expr_issue_code(issue.kind), issue.message))

        for fname in PATH_FIELDS.get(node.type, []):
            value = node.config.get(fname)
            if not isinstance(value, str):
                continue
            _check_bare_path(value, scope, f"/nodes/{i}/config/{fname}", errors)

        if node.type == "ai_step":
            inputs = node.config.get("inputs")
            if isinstance(inputs, dict):
                for key, value in inputs.items():
                    if isinstance(value, str):
                        _check_bare_path(value, scope, f"/nodes/{i}/config/inputs/{key}", errors)

        if node.type in ("db_read", "db_write"):
            params = node.config.get("params")
            if isinstance(params, dict):
                for key, value in params.items():
                    path_text = is_path_ref(value)
                    if path_text is not None:
                        _check_bare_path(
                            path_text, scope, f"/nodes/{i}/config/params/{key}/path", errors
                        )

        for fname in TEMPLATE_FIELDS.get(node.type, []):
            value = node.config.get(fname)
            if not isinstance(value, str):
                continue
            pointer = f"/nodes/{i}/config/{fname}"
            try:
                template_paths = templates.extract_paths(value)
            except templates.TemplateError as exc:
                errors.append(Issue(pointer, "bad_expression", str(exc)))
                continue
            for tp in template_paths:
                for issue in expressions.check_path(tp.path, scope):
                    errors.append(Issue(pointer, _map_expr_issue_code(issue.kind), issue.message))

        if node.type in ("db_read", "db_write"):
            sql = node.config.get("sql")
            if isinstance(sql, str):
                allowed_kinds = ("select",) if node.type == "db_read" else ("update", "insert")
                result = await checker.check(sql, allowed_kinds=allowed_kinds)
                if not result.ok:
                    errors.append(
                        Issue(
                            f"/nodes/{i}/config/sql",
                            "sql_rejected",
                            result.message or "SQL rejected",
                        )
                    )

            approval = node.config.get("approval")
            if node.type == "db_write" and approval == "auto":
                warnings.append(
                    Issue(
                        f"/nodes/{i}/config/approval",
                        "db_write_without_approval",
                        "db_write with approval: auto skips human review",
                    )
                )

        if node.type == "for_each":
            max_items = node.config.get("max_items")
            if isinstance(max_items, int) and max_items > 500:
                warnings.append(
                    Issue(
                        f"/nodes/{i}/config/max_items",
                        "for_each_max_items_high",
                        f"max_items {max_items} is high",
                    )
                )

    if not any(node.type == "notify" for node in id_to_node.values()):
        warnings.append(Issue("", "no_notify", "the workflow never notifies anyone"))

    return ValidationReport(valid=len(errors) == 0, errors=errors, warnings=warnings)


def _check_bare_path(text: str, scope: Scope, pointer: str, errors: list[Issue]) -> None:
    try:
        ast = expressions.parse(text)
    except expressions.ExpressionSyntaxError as exc:
        errors.append(Issue(pointer, "bad_expression", str(exc)))
        return
    if not isinstance(ast, PathAst):  # pragma: no cover - field regex already guarantees this
        errors.append(Issue(pointer, "bad_expression", "expected a bare path"))
        return
    for issue in expressions.check_path(ast, scope):
        errors.append(Issue(pointer, _map_expr_issue_code(issue.kind), issue.message))


def _map_expr_issue_code(kind: str) -> str:
    if kind in ("unresolved_path", "scope_violation"):
        return kind
    return "bad_expression"


def _check_expression_lengths(workflow: WorkflowDefinition, errors: list[Issue]) -> None:
    for i, node in enumerate(workflow.nodes):
        expr = node.config.get("expr") if node.type == "condition" else None
        if isinstance(expr, str) and len(expr) > expressions.MAX_EXPR_LENGTH:
            errors.append(
                Issue(
                    f"/nodes/{i}/config/expr",
                    "limit_exceeded",
                    f"expression is {len(expr)} characters (max {expressions.MAX_EXPR_LENGTH})",
                )
            )


def _json_pointer(loc: tuple[Any, ...]) -> str:
    if not loc:
        return ""
    return "/" + "/".join(str(part) for part in loc)


__all__ = ["validate", "ValidationReport", "Issue", "DefaultSqlChecker"]
