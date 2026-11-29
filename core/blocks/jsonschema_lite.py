"""A structural sanity check for "is this a valid JSON Schema" (used by `manual.input_schema` and
`ai_step.output_schema`), without a full Draft 2020-12 meta-schema validator.

A dependency on the `jsonschema` package (which would do this properly) was not added: it was
denied by the permission system, and the spec pre-approved only `croniter` and `hypothesis` as new
dependencies for this spec. This checks the shape of the keywords we actually expect building code
to use (`type`, `properties`, `items`, `required`) and rejects the obviously malformed; it does not
claim full meta-schema conformance.
"""

from __future__ import annotations

from typing import Any

_KNOWN_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


def structural_schema_error(node: Any, path: str = "$") -> str | None:
    if isinstance(node, bool):
        return None  # `true`/`false` are valid schemas
    if not isinstance(node, dict):
        return f"{path}: schema must be an object or boolean"
    if "type" in node:
        type_value = node["type"]
        types = type_value if isinstance(type_value, list) else [type_value]
        for t in types:
            if t not in _KNOWN_TYPES:
                return f"{path}.type: unknown type {t!r}"
    if "properties" in node:
        if not isinstance(node["properties"], dict):
            return f"{path}.properties: must be an object"
        for key, sub in node["properties"].items():
            error = structural_schema_error(sub, f"{path}.properties.{key}")
            if error is not None:
                return error
    if "items" in node:
        error = structural_schema_error(node["items"], f"{path}.items")
        if error is not None:
            return error
    if "required" in node:
        required = node["required"]
        if not isinstance(required, list) or not all(isinstance(r, str) for r in required):
            return f"{path}.required: must be a list of strings"
    return None
