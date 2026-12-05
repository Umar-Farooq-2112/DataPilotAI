"""Structured-output extraction, validation and the repair-retry prompt (R4).

`native`: the adapter already passed the schema to the provider's own feature; this module still
validates the result ("then validate the result anyway", docs/llm/interface.md). `emulated`: the
gateway appends the schema to the instructions itself (see `instruction_suffix`), extracts the
first valid JSON object from the reply (stripping code fences), and validates it the same way.
"""

import json
from typing import Any

import jsonschema


class NoJSONFound(ValueError):
    """Raised when no JSON value could be extracted from a provider's text reply."""


def instruction_suffix(schema: dict[str, Any]) -> str:
    return (
        "\n\nRespond with ONLY a single JSON value (no prose, no code fences) that matches "
        f"this JSON Schema:\n{json.dumps(schema)}"
    )


def strip_code_fences(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("```"):
        first_newline = stripped.find("\n")
        if first_newline != -1:
            stripped = stripped[first_newline + 1 :]
        if stripped.endswith("```"):
            stripped = stripped[:-3]
    return stripped.strip()


def extract_first_json_value(text: str) -> Any:
    """Extracts the first balanced top-level JSON object or array found in `text`."""
    candidate = strip_code_fences(text)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        pass

    openers = {"{": "}", "[": "]"}
    for i, char in enumerate(candidate):
        if char not in openers:
            continue
        closing = openers[char]
        depth = 0
        in_string = False
        escape = False
        for j in range(i, len(candidate)):
            c = candidate[j]
            if in_string:
                if escape:
                    escape = False
                elif c == "\\":
                    escape = True
                elif c == '"':
                    in_string = False
                continue
            if c == '"':
                in_string = True
            elif c == char:
                depth += 1
            elif c == closing:
                depth -= 1
                if depth == 0:
                    snippet = candidate[i : j + 1]
                    try:
                        return json.loads(snippet)
                    except json.JSONDecodeError:
                        break
        # try the next opener if this one didn't yield valid JSON
    raise NoJSONFound("no valid JSON object or array found in the reply")


def validate(data: Any, schema: dict[str, Any]) -> list[str]:
    """Returns a list of human-readable validation errors (empty = valid)."""
    validator_cls = jsonschema.validators.validator_for(schema)
    validator_cls.check_schema(schema)
    validator = validator_cls(schema)
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.path))
    return [f"{'/'.join(str(p) for p in e.path) or '<root>'}: {e.message}" for e in errors]


def repair_message(errors: list[str]) -> str:
    joined = "\n".join(f"- {e}" for e in errors)
    return (
        "Your previous reply did not match the required JSON Schema. Validation errors:\n"
        f"{joined}\n\nReply again with ONLY corrected JSON matching the schema."
    )


def make_strict(schema: dict[str, Any]) -> dict[str, Any]:
    """Recursively rewrites a JSON Schema so it satisfies OpenAI/Azure "strict" structured-output
    mode: every object gets `additionalProperties: false` and every one of its properties listed
    in `required`; a property that wasn't already required has its type widened to admit `null`
    (strict mode still requires the key to be present in the reply, just allows a null value).

    Callers hand-write schemas without strict mode in mind (every provider-config model, tool spec
    or structured-output schema in this codebase predates it), so every adapter that turns on
    `strict: true` (`core.llm_gateway.providers._openai_shared.build_response_format`) normalizes
    through this first rather than requiring each caller to hand-satisfy the format itself -
    fixing a real bug where a hand-written, non-strict schema 400'd before the model ever ran.
    """
    if not isinstance(schema, dict):
        return schema
    result = dict(schema)
    if result.get("type") == "object" and isinstance(result.get("properties"), dict):
        properties: dict[str, Any] = {
            name: make_strict(prop) for name, prop in result["properties"].items()
        }
        required = set(result.get("required", []))
        for name, prop in properties.items():
            if name in required or not isinstance(prop, dict):
                continue
            prop_type = prop.get("type")
            if isinstance(prop_type, str) and prop_type != "null":
                prop["type"] = [prop_type, "null"]
            elif isinstance(prop_type, list) and "null" not in prop_type:
                prop["type"] = [*prop_type, "null"]
        result["properties"] = properties
        result["required"] = list(properties)
        result["additionalProperties"] = False
    if isinstance(result.get("items"), dict):
        result["items"] = make_strict(result["items"])
    return result
