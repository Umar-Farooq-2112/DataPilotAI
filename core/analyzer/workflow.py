"""Builds the analysis workflow definition (SPEC-008 R1) in code: `kb_snapshot` ->
`for_each(kb_profile_table)` -> (done) `kb_meanings` -> `kb_relationships` -> `kb_rules` ->
`kb_trends` -> `kb_persist`. Not a user-authored workflow: this dict is handed straight to
`core.engine.service.start_run`, bypassing `core/workflows/validate.py` (which would reject
`internal=True` nodes in a user submission, SPEC-007 R14) since it is built by trusted code, not
accepted from a request body.
"""

from __future__ import annotations

from typing import Any

ANALYSIS_WORKFLOW_SCHEMA_VERSION = 1

SNAPSHOT_NODE = "snapshot"
PROFILE_LOOP_NODE = "profile_loop"
PROFILE_TABLE_NODE = "profile_table"
MEANINGS_NODE = "meanings"
RELATIONSHIPS_NODE = "relationships"
RULES_NODE = "rules"
TRENDS_NODE = "trends"
PERSIST_NODE = "persist"


def build_analysis_workflow() -> dict[str, Any]:
    """The `definition` dict passed to `start_run(kind="analysis", ...)` (R1)."""
    return {
        "schema_version": ANALYSIS_WORKFLOW_SCHEMA_VERSION,
        "name": "Knowledge map analysis",
        "description": "Schema snapshot, profiling, meanings, relationships, rules and trends.",
        "trigger": {"type": "manual", "config": {}},
        "nodes": [
            {"id": SNAPSHOT_NODE, "type": "kb_snapshot", "version": 1, "config": {}},
            {
                "id": PROFILE_LOOP_NODE,
                "type": "for_each",
                "version": 1,
                "config": {"items": f"{SNAPSHOT_NODE}.tables", "max_items": 500},
            },
            {"id": PROFILE_TABLE_NODE, "type": "kb_profile_table", "version": 1, "config": {}},
            {"id": MEANINGS_NODE, "type": "kb_meanings", "version": 1, "config": {}},
            {"id": RELATIONSHIPS_NODE, "type": "kb_relationships", "version": 1, "config": {}},
            {"id": RULES_NODE, "type": "kb_rules", "version": 1, "config": {}},
            {"id": TRENDS_NODE, "type": "kb_trends", "version": 1, "config": {}},
            {"id": PERSIST_NODE, "type": "kb_persist", "version": 1, "config": {}},
        ],
        "edges": [
            {"from": SNAPSHOT_NODE, "to": PROFILE_LOOP_NODE},
            {"from": PROFILE_LOOP_NODE, "to": PROFILE_TABLE_NODE, "when": "each"},
            {"from": PROFILE_LOOP_NODE, "to": MEANINGS_NODE, "when": "done"},
            {"from": MEANINGS_NODE, "to": RELATIONSHIPS_NODE},
            {"from": RELATIONSHIPS_NODE, "to": RULES_NODE},
            {"from": RULES_NODE, "to": TRENDS_NODE},
            {"from": TRENDS_NODE, "to": PERSIST_NODE},
        ],
    }


__all__ = [
    "ANALYSIS_WORKFLOW_SCHEMA_VERSION",
    "SNAPSHOT_NODE",
    "PROFILE_LOOP_NODE",
    "PROFILE_TABLE_NODE",
    "MEANINGS_NODE",
    "RELATIONSHIPS_NODE",
    "RULES_NODE",
    "TRENDS_NODE",
    "PERSIST_NODE",
    "build_analysis_workflow",
]
