"""Shared status-column heuristics for `stuck_status_followup` and `status_update_tool`.

shortcut: there is no confirmed-rule signal for "which allowed_values are terminal" or "which one
is the explicit follow-up status" (SPEC-008's rule miners only produce `allowed_values`, not a
labeled state machine) unless a `status_transition` rule also exists for the column. Until then
this uses a small, common-sense name list; `docs/knowledge-map/suggestions.md` documents the
limit and the upgrade path (a future rule miner that infers terminal states from `status_transition`
history, SPEC-008 already models transitions, just not "terminal" explicitly).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_TERMINAL_NAMES = {
    "completed",
    "complete",
    "delivered",
    "cancelled",
    "canceled",
    "closed",
    "done",
    "fulfilled",
    "returned",
    "refunded",
    "resolved",
    "rejected",
    "archived",
}

_FOLLOWUP_PATTERN = re.compile(r"follow.?up", re.IGNORECASE)


def non_terminal_values(allowed_values: Sequence[object]) -> list[object]:
    """Allowed values that are not an obviously-terminal state (by name). Falls back to "every
    value except the last" when none of the known terminal names appear, since the last value in
    an authored allowed-values list is conventionally the end state."""
    names = [str(v).strip().lower() for v in allowed_values]
    non_terminal = [
        v for v, name in zip(allowed_values, names, strict=True) if name not in _TERMINAL_NAMES
    ]
    if len(non_terminal) < len(allowed_values):
        return non_terminal
    return list(allowed_values[:-1]) if len(allowed_values) > 1 else list(allowed_values)


def explicit_followup_value(allowed_values: Sequence[object]) -> object | None:
    for value in allowed_values:
        if _FOLLOWUP_PATTERN.search(str(value)):
            return value
    return None


__all__ = ["non_terminal_values", "explicit_followup_value"]
