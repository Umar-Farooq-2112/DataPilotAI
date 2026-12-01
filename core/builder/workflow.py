"""Builds the `suggest`/`build` run definitions (R2/R7) in code, exactly like
`core/analyzer/workflow.py` builds the `analysis` run: handed straight to
`core.engine.service.start_run`, bypassing `core/workflows/validate.py` (which rejects
`internal=True` nodes from a user submission) since these are built by trusted code.

**Known gap** (flagged here and in this spec's "Implemented" section): R2's "also triggered after
an analysis completes" is not wired up. Doing so safely means hooking `core/engine/materialize.py`'s
`_finish_run` (SPEC-007, already implemented/merged) without disturbing its transaction boundaries;
given the risk of destabilizing a tested module for a parenthetical convenience (not a numbered
acceptance criterion), only the explicit `POST /v1/suggestions/refresh` path is implemented. A
connection owner refreshes suggestions manually after an analysis, same as before this spec.
"""

from __future__ import annotations

from typing import Any

SUGGEST_WORKFLOW_SCHEMA_VERSION = 1
BUILD_WORKFLOW_SCHEMA_VERSION = 1


def build_suggest_workflow() -> dict[str, Any]:
    """The `definition` dict passed to `start_run(kind="suggest", ...)` (R2)."""
    return {
        "schema_version": SUGGEST_WORKFLOW_SCHEMA_VERSION,
        "name": "Suggestions: refresh",
        "description": "Runs every applicable template, scores, rewrites and persists suggestions.",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {"id": "suggest_generate", "type": "suggest_generate", "version": 1, "config": {}},
            {"id": "suggest_persist", "type": "suggest_persist", "version": 1, "config": {}},
        ],
        "edges": [{"from": "suggest_generate", "to": "suggest_persist"}],
    }


def build_build_workflow() -> dict[str, Any]:
    """The `definition` dict passed to `start_run(kind="build", ...)` (R7)."""
    return {
        "schema_version": BUILD_WORKFLOW_SCHEMA_VERSION,
        "name": "Plain-English builder",
        "description": "build_context -> build_generate -> build_validate -> build_lint -> "
        "build_review -> build_persist.",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {"id": "build_context", "type": "build_context", "version": 1, "config": {}},
            {"id": "build_generate", "type": "build_generate", "version": 1, "config": {}},
            {"id": "build_validate", "type": "build_validate", "version": 1, "config": {}},
            {"id": "build_lint", "type": "build_lint", "version": 1, "config": {}},
            {"id": "build_review", "type": "build_review", "version": 1, "config": {}},
            {"id": "build_persist", "type": "build_persist", "version": 1, "config": {}},
        ],
        "edges": [
            {"from": "build_context", "to": "build_generate"},
            {"from": "build_generate", "to": "build_validate"},
            {"from": "build_validate", "to": "build_lint"},
            {"from": "build_lint", "to": "build_review"},
            {"from": "build_review", "to": "build_persist"},
        ],
    }


__all__ = [
    "SUGGEST_WORKFLOW_SCHEMA_VERSION",
    "BUILD_WORKFLOW_SCHEMA_VERSION",
    "build_suggest_workflow",
    "build_build_workflow",
]
