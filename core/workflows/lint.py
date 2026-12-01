"""`lint_workflow` (SPEC-011 R7.4): warnings on top of a structurally valid workflow, used by the
plain-English builder's `build_lint` step and exposed through `POST /v1/workflows/validate`'s
`warnings` (merged with `core/workflows/validate.py`'s own warnings there).

Codes: `write_without_where` (a `db_write` with no `WHERE` clause - an `INSERT` never needs one, so
it is exempt), `pii_to_model` (a column that looks like PII, by name, flows from a `db_read`'s
`SELECT` list into an `ai_step`'s `inputs`), `large_loop` (`for_each.max_items > 200`),
`auto_approval_requested` (a `db_write` with `approval: auto`; the builder itself rewrites this to
`always` before persisting and records the rewrite in its warnings, see
`core/blocks/builder_nodes.py`'s `build_lint`)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import sqlglot
import sqlglot.expressions as sge
from pydantic import ValidationError

from core.analyzer.masking import column_name_suggests_pii
from core.workflows.schema import WorkflowDefinition

LARGE_LOOP_THRESHOLD = 200


@dataclass(frozen=True)
class LintIssue:
    path: str
    code: str
    message: str


def _has_where(sql: str) -> bool:
    try:
        parsed = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001 - unparsable SQL is validate()'s problem, not lint's
        return True
    if not isinstance(parsed, sge.Update):
        return True  # only UPDATE needs a WHERE; INSERT/SELECT are exempt
    return parsed.args.get("where") is not None


def _selected_columns(sql: str) -> list[str]:
    try:
        parsed = sqlglot.parse_one(sql, read="postgres")
    except Exception:  # noqa: BLE001
        return []
    if not isinstance(parsed, sge.Select):
        return []
    names = []
    for projection in parsed.selects:
        name = projection.alias_or_name
        if name:
            names.append(name)
    return names


def lint_workflow(definition: dict[str, Any]) -> list[LintIssue]:
    try:
        workflow = WorkflowDefinition.model_validate(definition)
    except ValidationError:
        return []  # schema errors are validate()'s job; lint only runs on a valid shape

    issues: list[LintIssue] = []
    db_read_columns: dict[str, list[str]] = {}

    for i, n in enumerate(workflow.nodes):
        pointer = f"/nodes/{i}"
        if n.type == "db_write":
            sql = n.config.get("sql", "")
            if isinstance(sql, str) and not _has_where(sql):
                issues.append(
                    LintIssue(
                        f"{pointer}/config/sql",
                        "write_without_where",
                        "this UPDATE has no WHERE clause and would affect every row",
                    )
                )
            if n.config.get("approval") == "auto":
                issues.append(
                    LintIssue(
                        f"{pointer}/config/approval",
                        "auto_approval_requested",
                        "db_write with approval: auto skips human review",
                    )
                )
        elif n.type == "db_read":
            sql = n.config.get("sql", "")
            if isinstance(sql, str):
                db_read_columns[n.id] = _selected_columns(sql)
        elif n.type == "for_each":
            max_items = n.config.get("max_items")
            if isinstance(max_items, int) and max_items > LARGE_LOOP_THRESHOLD:
                issues.append(
                    LintIssue(
                        f"{pointer}/config/max_items",
                        "large_loop",
                        f"max_items {max_items} exceeds {LARGE_LOOP_THRESHOLD}",
                    )
                )

    for i, n in enumerate(workflow.nodes):
        if n.type != "ai_step":
            continue
        inputs = n.config.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for name, path in inputs.items():
            if not isinstance(path, str):
                continue
            root = path.split(".", 1)[0]
            columns = db_read_columns.get(root, [])
            pii_columns = [c for c in columns if column_name_suggests_pii(c)]
            if pii_columns:
                issues.append(
                    LintIssue(
                        f"/nodes/{i}/config/inputs/{name}",
                        "pii_to_model",
                        f"{', '.join(pii_columns)} looks like PII and flows into an ai_step",
                    )
                )

    return issues


__all__ = ["LintIssue", "lint_workflow", "LARGE_LOOP_THRESHOLD"]
