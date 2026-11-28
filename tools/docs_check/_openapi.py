"""Shared OpenAPI helpers for the docs checkers. `docs/api/openapi.yaml` holds JSON content
(valid YAML, since JSON is a YAML subset) so generating and reading it needs no extra dependency
beyond the stdlib `json` module."""

import json
from pathlib import Path
from typing import Any


def generate_spec() -> dict[str, Any]:
    from apps.api.app import create_app

    spec: dict[str, Any] = create_app().openapi()
    return spec


def load_spec(openapi_path: Path) -> dict[str, Any] | None:
    if not openapi_path.exists():
        return None
    spec: dict[str, Any] = json.loads(openapi_path.read_text(encoding="utf-8"))
    return spec


def write_spec(openapi_path: Path, spec: dict[str, Any]) -> None:
    openapi_path.parent.mkdir(parents=True, exist_ok=True)
    openapi_path.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n", encoding="utf-8")
