"""`make docs-check`: runs every doc checker (1-6, 8-10) and reports every failure with a clear
message. Checker 7 (spec-id reference) only applies in CI, where it runs as its own step against
the pull request body."""

import sys
from pathlib import Path

from core.blocks.registry import REGISTERED_BLOCK_TYPES
from core.common.registry import Base
from core.llm_gateway.registry import REGISTERED_PROVIDER_KINDS
from tools.docs_check import (
    endpoint_coverage,
    field_tables,
    headers,
    links,
    migration_heads,
    node_provider_coverage,
    openapi_freshness,
    table_coverage,
    workflow_schema_freshness,
)

DOCS_DIR = Path("docs")
REPO_ROOT = Path(".")
OPENAPI_PATH = DOCS_DIR / "api" / "openapi.yaml"
ENDPOINTS_DIR = DOCS_DIR / "api" / "endpoints"
NODES_DIR = DOCS_DIR / "workflow" / "nodes"
PROVIDERS_DIR = DOCS_DIR / "llm" / "providers"
DATA_MODEL_DOC = DOCS_DIR / "architecture" / "data-model.md"
WORKFLOW_SCHEMA_PATH = DOCS_DIR / "workflow" / "workflow.schema.json"


def main() -> int:
    problems: list[str] = []
    problems += headers.check(DOCS_DIR)
    problems += links.check(DOCS_DIR, REPO_ROOT)
    problems += openapi_freshness.check(OPENAPI_PATH)
    problems += endpoint_coverage.check(OPENAPI_PATH, ENDPOINTS_DIR)
    problems += field_tables.check(OPENAPI_PATH, ENDPOINTS_DIR)
    problems += node_provider_coverage.check(
        REGISTERED_BLOCK_TYPES, REGISTERED_PROVIDER_KINDS, NODES_DIR, PROVIDERS_DIR
    )
    problems += node_provider_coverage.check_node_docs_current(NODES_DIR)
    problems += migration_heads.check()
    problems += table_coverage.check(set(Base.metadata.tables.keys()), DATA_MODEL_DOC)
    problems += workflow_schema_freshness.check(WORKFLOW_SCHEMA_PATH)

    if problems:
        print(f"docs-check found {len(problems)} problem(s):\n")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print("docs-check: all checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
