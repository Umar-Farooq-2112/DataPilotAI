"""`make schemas` (R9): generates `docs/workflow/workflow.schema.json` from the Pydantic models —
the workflow model plus each registered node's config/output schema under `$defs`. Never edit the
generated file by hand; a docs-check checker fails if it differs from a fresh generation.

Each node's schema is embedded as its own JSON Schema *resource* (given its own `$id`, Draft
2020-12 ``https://json-schema.org/understanding-json-schema/structuring.html#id``) so its internal
`$ref`s (to its own nested `$defs`, e.g. `transform`'s per-operation variants) keep resolving
correctly once nested inside the bigger document, instead of being silently rewritten.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.blocks.registry import list_nodes
from core.workflows.schema import WorkflowDefinition


def _pascal(snake: str) -> str:
    return "".join(part.capitalize() for part in snake.split("_"))


def generate_schema() -> dict[str, Any]:
    schema = WorkflowDefinition.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "Datapilot workflow definition"
    defs: dict[str, Any] = schema.setdefault("$defs", {})

    node_catalog: dict[str, Any] = {}
    for spec in list_nodes():
        key = f"{_pascal(spec.type)}V{spec.version}"
        config_schema = spec.config_model.model_json_schema()
        config_schema["$id"] = f"#/$defs/{key}Config"
        output_schema = spec.output_model.model_json_schema()
        output_schema["$id"] = f"#/$defs/{key}Output"
        defs[f"{key}Config"] = config_schema
        defs[f"{key}Output"] = output_schema
        node_catalog[spec.type] = {
            "kind": spec.kind,
            "version": spec.version,
            "config": f"#/$defs/{key}Config",
            "output": f"#/$defs/{key}Output",
        }

    schema["nodeCatalog"] = node_catalog
    schema["$comment"] = (
        "nodeCatalog maps each registered node type to its config/output schema under $defs, for "
        "tooling (the visual editor, the builder). The top-level `nodes[].config` is intentionally "
        "left as a generic object here: per-node-type structural validation is `core/workflows/"
        "validate.py`'s job, which also produces the specific error codes in docs/specs/"
        "SPEC-006-workflow-schema-and-nodes.md R7."
    )
    return schema


def write_schema(path: Path) -> None:
    schema = generate_schema()
    path.write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write_schema(Path("docs/workflow/workflow.schema.json"))
    print("wrote docs/workflow/workflow.schema.json")
