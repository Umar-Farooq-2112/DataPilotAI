"""Checker 10 (R9): `docs/workflow/workflow.schema.json` must match a fresh `make schemas`
generation byte-for-byte; a stale committed file fails `docs-check`."""

import json
from pathlib import Path

from tools.docs_gen.schema import generate_schema


def check(schema_path: Path) -> list[str]:
    problems: list[str] = []
    fresh = json.dumps(generate_schema(), indent=2, sort_keys=True) + "\n"
    if not schema_path.exists():
        return [f"{schema_path} does not exist; run `make schemas`"]
    committed = schema_path.read_text(encoding="utf-8")
    if committed != fresh:
        problems.append(f"{schema_path} is stale; run `make schemas` and commit the result")
    return problems
