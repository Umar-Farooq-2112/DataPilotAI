"""Checker 4: for each OpenAPI operation, docs/api/endpoints/*.md has a `## METHOD path` section
with Request/Response/Errors headings. Health routes must be covered in system.md."""

from pathlib import Path
from typing import Any

from tools.docs_check._openapi import load_spec
from tools.docs_check._sections import doc_sections

REQUIRED_HEADINGS = ("### Request", "### Response", "### Errors")
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
HEALTH_ROUTES = {("GET", "/healthz"), ("GET", "/readyz"), ("GET", "/v1/system/info")}


def operations(spec: dict[str, Any]) -> set[tuple[str, str]]:
    ops: set[tuple[str, str]] = set()
    for path, methods in spec.get("paths", {}).items():
        for method in methods:
            if method.upper() in HTTP_METHODS:
                ops.add((method.upper(), path))
    return ops


def check(openapi_path: Path, endpoints_dir: Path) -> list[str]:
    spec = load_spec(openapi_path)
    if spec is None:
        return [f"{openapi_path}: does not exist; run `make openapi`"]

    sections = doc_sections(endpoints_dir)
    problems: list[str] = []
    for method, path in sorted(operations(spec)):
        key = (method, path)
        if key in HEALTH_ROUTES:
            expected_file = endpoints_dir / "system.md"
            if key not in sections or sections[key][0] != expected_file:
                problems.append(f"{method} {path}: must be documented in {expected_file}")
                continue
        if key not in sections:
            problems.append(
                f"{method} {path}: no `## {method} {path}` section in {endpoints_dir}/*.md"
            )
            continue
        _, body = sections[key]
        missing = [heading for heading in REQUIRED_HEADINGS if heading not in body]
        if missing:
            problems.append(f"{method} {path}: missing heading(s) {', '.join(missing)}")
    return problems


if __name__ == "__main__":
    import sys

    issues = check(Path("docs/api/openapi.yaml"), Path("docs/api/endpoints"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
