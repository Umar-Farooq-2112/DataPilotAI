"""`make docs-nodes` (R11): refreshes the generated Config/Outputs tables inside
`docs/workflow/nodes/<type>.md` for every registered node, between `<!-- generated:config -->` /
`<!-- generated:outputs -->` and `<!-- /generated -->` markers. Everything else in the file (the
hand-written sections, following `docs/workflow/nodes/_template.md`) is left untouched; if the file
does not exist yet, a minimal skeleton is created from the template."""

from __future__ import annotations

import json
import re
import types
from pathlib import Path
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel
from pydantic.fields import FieldInfo
from pydantic_core import PydanticUndefined

from core.blocks.base import NodeSpec
from core.blocks.registry import list_nodes

_MARKER_RE = {
    "config": re.compile(r"(<!-- generated:config -->\n)(.*?)(\n<!-- /generated -->)", re.DOTALL),
    "outputs": re.compile(r"(<!-- generated:outputs -->\n)(.*?)(\n<!-- /generated -->)", re.DOTALL),
}


def _type_name(annotation: Any) -> str:
    if annotation is type(None):
        return "null"
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        return " \\| ".join(_type_name(a) for a in get_args(annotation))
    if origin is not None:
        args = ", ".join(_type_name(a) for a in get_args(annotation))
        origin_name = getattr(origin, "__name__", str(origin))
        return f"{origin_name}[{args}]"
    name = getattr(annotation, "__name__", None)
    if isinstance(name, str):
        return name
    return str(annotation).replace("typing.", "")


def _constraints(field_info: FieldInfo) -> str:
    parts: list[str] = []
    for meta in getattr(field_info, "metadata", []):
        parts.append(str(meta))
    if getattr(field_info, "discriminator", None):
        parts.append(f"discriminator={field_info.discriminator}")
    return "; ".join(parts)


def _default_text(field_info: FieldInfo) -> str:
    if field_info.default is PydanticUndefined:
        return ""
    if field_info.default_factory is not None:
        return ""
    return repr(field_info.default)


def _field_rows(model: type[BaseModel]) -> list[tuple[str, str, str, str, str, str]]:
    rows = []
    for name, info in model.model_fields.items():
        required = "yes" if info.is_required() else "no"
        rows.append(
            (
                name,
                _type_name(info.annotation),
                required,
                _default_text(info),
                _constraints(info),
                info.description or "",
            )
        )
    return rows


_TABLE_HEADER = (
    "| Field | Type | Required | Default | Constraints | Description |\n"
    "| --- | --- | --- | --- | --- | --- |"
)


def _render_table(rows: list[tuple[str, str, str, str, str, str]]) -> str:
    header = _TABLE_HEADER
    if not rows:
        return header
    lines = [header]
    for row in rows:
        lines.append("| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |")
    return "\n".join(lines)


def generate_config_table(spec: NodeSpec) -> str:
    return _render_table(_field_rows(spec.config_model))


def generate_outputs_table(spec: NodeSpec) -> str:
    return _render_table(_field_rows(spec.output_model))


def _skeleton(spec: NodeSpec) -> str:
    purpose_line = (
        f"purpose: Node doc for `{spec.type}` (version {spec.version}), generated tables "
        "plus hand-written behavior."
    )
    policy_hooks_line = (
        "**Policy hooks:** none in SPEC-006; see `docs/engine/policy-approvals-undo.md` "
        "(SPEC-009) for write/approval nodes."
    )
    cost_line = (
        "Calls a model at the configured tier."
        if spec.side_effects == "calls_model"
        else "No model calls."
    )
    return f"""---
status: approved
owner: core/blocks
last_reviewed: 2026-11-29
{purpose_line}
---
# `{spec.type}` (version {spec.version})

**Purpose:** {spec.description}
**Category:** {spec.category}
**Side effects:** {spec.side_effects}
{policy_hooks_line}

## Config
<!-- generated:config -->
{generate_config_table(spec)}
<!-- /generated -->

Example config (JSON):
```json
{json.dumps(spec.example, indent=2)}
```

## Inputs
What it reads from earlier nodes, as `node_id.field` paths; see `docs/workflow/schema.md`.

## Outputs
<!-- generated:outputs -->
{generate_outputs_table(spec)}
<!-- /generated -->

## Behavior
Implemented by the durable engine (SPEC-007); this spec only defines the config/output shape and
registers the node type.

## Errors and retries
| Error | Retryable | What the engine does |
| --- | --- | --- |
| (defined in SPEC-007) | | |

## Cost
{cost_line}

## Example
See `docs/workflow/schema.md` for a full workflow using this node.
"""


def update_doc(path: Path, spec: NodeSpec) -> bool:
    """Returns True if the file was created or its generated sections changed."""
    config_table = generate_config_table(spec)
    outputs_table = generate_outputs_table(spec)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_skeleton(spec), encoding="utf-8")
        return True
    text = path.read_text(encoding="utf-8")
    original = text
    text = _MARKER_RE["config"].sub(lambda m: m.group(1) + config_table + m.group(3), text, count=1)
    text = _MARKER_RE["outputs"].sub(
        lambda m: m.group(1) + outputs_table + m.group(3), text, count=1
    )
    if text != original:
        path.write_text(text, encoding="utf-8")
        return True
    return False


def update_all(nodes_dir: Path) -> list[str]:
    changed = []
    for spec in list_nodes():
        path = nodes_dir / f"{spec.type}.md"
        if update_doc(path, spec):
            changed.append(spec.type)
    return changed


if __name__ == "__main__":
    changed_types = update_all(Path("docs/workflow/nodes"))
    if changed_types:
        print(f"updated: {', '.join(changed_types)}")
    else:
        print("docs/workflow/nodes/*.md already current")
