"""`kb_persist`'s carry-over logic (SPEC-008 R9): matches a new analysis's candidate items to the
previous analysis by `(kind, subject)` (for rules, `subject` already encodes the rule's type and
normalized params, see `core/analyzer/nodes.py`'s `rule_subject`), and decides whether a previous
`confirmed`/`rejected` decision carries over or the item re-opens as `suggested`.

For a rule, "not materially worse" (R9) means: the new violation rate is not more than double the
previous one, the new violation rate is not above 1%, and new support is not below half the
previous support. Every other kind (table/column meaning, relationship, trend) has no comparable
violation-rate concept, so a matched item there always carries its previous decision over
unchanged (documented decision, since R9 gives explicit numeric thresholds only for rules).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

Status = Literal["suggested", "confirmed", "rejected"]

MAX_VIOLATION_RATE_ABSOLUTE = 0.01  # 1%
MAX_VIOLATION_RATE_MULTIPLIER = 2.0
MIN_SUPPORT_RATIO = 0.5


class PreviousItem(BaseModel):
    """The previous analysis's matching fields for one knowledge item (R9)."""

    model_config = ConfigDict(frozen=True)

    kind: str
    subject: str
    status: Status
    decided_by: str | None = None
    decided_at: datetime | None = None
    violation_rate: float | None = None
    support: int | None = None


def match_previous(
    previous_items: list[PreviousItem], kind: str, subject: str
) -> PreviousItem | None:
    for item in previous_items:
        if item.kind == kind and item.subject == subject:
            return item
    return None


def carry_over_rule_decision(
    previous: PreviousItem, *, new_violation_rate: float, new_support: int
) -> tuple[Status, dict[str, object] | None]:
    """Returns the new status and, if the item re-opens, the `body.previous_decision` to record."""
    if previous.status not in ("confirmed", "rejected"):
        return "suggested", None

    old_violation_rate = previous.violation_rate or 0.0
    old_support = previous.support or 0
    materially_worse = (
        new_violation_rate > old_violation_rate * MAX_VIOLATION_RATE_MULTIPLIER
        or new_violation_rate > MAX_VIOLATION_RATE_ABSOLUTE
        or new_support < old_support * MIN_SUPPORT_RATIO
    )
    if not materially_worse:
        return previous.status, None

    previous_decision: dict[str, object] = {
        "status": previous.status,
        "decided_by": previous.decided_by,
        "decided_at": previous.decided_at.isoformat() if previous.decided_at else None,
    }
    return "suggested", previous_decision


def carry_over_default(previous: PreviousItem) -> tuple[Status, dict[str, object] | None]:
    """Non-rule kinds: a matched item's decision always carries over unchanged (see module
    docstring)."""
    return previous.status, None


__all__ = [
    "Status",
    "MAX_VIOLATION_RATE_ABSOLUTE",
    "MAX_VIOLATION_RATE_MULTIPLIER",
    "MIN_SUPPORT_RATIO",
    "PreviousItem",
    "match_previous",
    "carry_over_rule_decision",
    "carry_over_default",
]
