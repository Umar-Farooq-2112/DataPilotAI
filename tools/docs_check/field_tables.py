"""Checker 5: every property of a request/response schema appears in the matching field table."""

from pathlib import Path
from typing import Any

from tools.docs_check._openapi import load_spec
from tools.docs_check._sections import doc_sections, subsections
from tools.docs_check.endpoint_coverage import HTTP_METHODS


def _resolve_schema(spec: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any]:
    ref = schema.get("$ref")
    if ref and ref.startswith("#/components/schemas/"):
        name = ref.rsplit("/", 1)[-1]
        resolved: dict[str, Any] = spec.get("components", {}).get("schemas", {}).get(name, {})
        return resolved
    return schema


def _schema_properties(spec: dict[str, Any], schema: dict[str, Any]) -> list[str]:
    resolved = _resolve_schema(spec, schema)
    properties: dict[str, Any] = resolved.get("properties") or {}
    return list(properties.keys())


def _request_schema(operation: dict[str, Any]) -> dict[str, Any] | None:
    body = operation.get("requestBody")
    if not body:
        return None
    content = body.get("content", {}).get("application/json", {})
    schema: dict[str, Any] | None = content.get("schema")
    return schema


def _response_schemas(operation: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    schemas: list[tuple[str, dict[str, Any]]] = []
    for status, response in operation.get("responses", {}).items():
        content = response.get("content", {}).get("application/json", {})
        schema = content.get("schema")
        if schema:
            schemas.append((status, schema))
    return schemas


def check(openapi_path: Path, endpoints_dir: Path) -> list[str]:
    spec = load_spec(openapi_path)
    if spec is None:
        return [f"{openapi_path}: does not exist; run `make openapi`"]

    sections = doc_sections(endpoints_dir)
    problems: list[str] = []

    for path, methods in spec.get("paths", {}).items():
        for method, operation in methods.items():
            if method.upper() not in HTTP_METHODS:
                continue
            key = (method.upper(), path)
            if key not in sections:
                continue  # reported by endpoint_coverage instead
            doc_path, body = sections[key]
            parts = subsections(body)

            request_schema = _request_schema(operation)
            if request_schema:
                request_text = parts.get("Request", "")
                for prop in _schema_properties(spec, request_schema):
                    if prop not in request_text:
                        problems.append(
                            f"{method.upper()} {path}: request property `{prop}` missing from "
                            f"the field table in {doc_path}"
                        )

            response_schemas = _response_schemas(operation)
            if response_schemas:
                response_text = "\n".join(v for k, v in parts.items() if k.startswith("Response"))
                for status, schema in response_schemas:
                    for prop in _schema_properties(spec, schema):
                        if prop not in response_text:
                            problems.append(
                                f"{method.upper()} {path}: response property `{prop}` ({status}) "
                                f"missing from the field table in {doc_path}"
                            )
    return problems


if __name__ == "__main__":
    import sys

    issues = check(Path("docs/api/openapi.yaml"), Path("docs/api/endpoints"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
