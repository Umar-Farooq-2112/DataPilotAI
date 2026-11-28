"""Checker 3: regenerate the OpenAPI spec in memory and diff against docs/api/openapi.yaml."""

import json
from pathlib import Path

from tools.docs_check._openapi import generate_spec, load_spec


def check(openapi_path: Path) -> list[str]:
    generated = generate_spec()
    on_disk = load_spec(openapi_path)
    if on_disk is None:
        return [f"{openapi_path}: does not exist; run `make openapi`"]
    if json.dumps(generated, sort_keys=True) != json.dumps(on_disk, sort_keys=True):
        return [f"{openapi_path}: stale; run `make openapi` to regenerate"]
    return []


if __name__ == "__main__":
    import sys

    issues = check(Path("docs/api/openapi.yaml"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
