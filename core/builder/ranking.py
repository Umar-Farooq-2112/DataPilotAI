"""Suggestion ranking (R4): `score = impact x confidence x feasibility`, each in `[0, 1]`.

- **impact**: affected-row share (bounded by evidence, e.g. "312 of 4,000 orders") combined with
  table size and business role (`fact > dimension > lookup`, per R4; `log`/`bridge`/`other` sit at
  the lower end alongside `lookup`).
- **confidence**: the minimum confidence of the knowledge items a template used (R4); callers pass
  the smallest of whatever table/column/rule confidences the match depended on.
- **feasibility**: `1.0` when everything needed is confirmed and writable/readable (R4), reduced
  when evidence is approximate (sampled) or a needed item is only `suggested`, not `confirmed`.

Documented in `docs/knowledge-map/suggestions.md`.
"""

from __future__ import annotations

from core.builder.base import ScoreParts

ROLE_WEIGHT: dict[str, float] = {
    "fact": 1.0,
    "dimension": 0.7,
    "lookup": 0.4,
    "log": 0.5,
    "bridge": 0.4,
    "other": 0.4,
}


def role_weight(role: str) -> float:
    return ROLE_WEIGHT.get(role, 0.4)


def impact_from_share(*, affected: int, total: int, role: str) -> float:
    """`share` dominates: a template that touches more of the table matters more; `role` and table
    size are secondary multipliers so a tiny lookup table never outranks a large fact table."""
    share = 0.0 if total <= 0 else min(1.0, affected / total)
    size_factor = min(1.0, total / 10_000) if total > 0 else 0.0
    base = 0.4 + 0.6 * share  # a nonzero affected count is never scored at 0 impact
    return round(max(0.0, min(1.0, base * (0.5 + 0.5 * size_factor) * role_weight(role))), 3)


def impact_from_count(*, count: int, role: str, saturation: int = 500) -> float:
    """For templates with no natural "share of a table" (an mcp_tool, a workflow): impact grows
    with the evidence count up to `saturation`, then flattens."""
    magnitude = min(1.0, count / saturation) if saturation > 0 else 0.0
    base = 0.3 + 0.7 * magnitude
    return round(max(0.0, min(1.0, base * role_weight(role))), 3)


def feasibility(
    *, all_confirmed: bool = True, approximate: bool = False, writable: bool = True
) -> float:
    value = 1.0
    if not all_confirmed:
        value *= 0.6
    if approximate:
        value *= 0.8
    if not writable:
        value *= 0.3
    return round(value, 3)


def combine(impact: float, confidence: float, feasibility_: float) -> ScoreParts:
    return ScoreParts(
        impact=max(0.0, min(1.0, impact)),
        confidence=max(0.0, min(1.0, confidence)),
        feasibility=max(0.0, min(1.0, feasibility_)),
    )


__all__ = [
    "ROLE_WEIGHT",
    "role_weight",
    "impact_from_share",
    "impact_from_count",
    "feasibility",
    "combine",
]
