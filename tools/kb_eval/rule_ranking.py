"""Deterministic ranking-signal comparison for mined rules (WS4 Part B, `RESEARCH_PLAN.md`
section 4): for each candidate ranking signal already available on a `MinedRule` (support,
succinctness, coverage, violation rate), does sorting rules by that signal alone put the
ground-truth-matching rules ahead of the rest?

This is a precision/recall-style, code-only comparison against the Datapilot Store's own
self-generated `ground_truth.json` - explicitly NOT a claim about what a human reviewer would
prefer, which needs the owner's own 100-rule labeled sample (left out of scope, see
`docs/research/handoff/WS4.md`). Pure functions only: the caller supplies each rule's already-
computed signal values and ground-truth label, so this module never touches a database or an LLM.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel

Signal = Literal["support", "succinctness", "coverage", "inverse_violation_rate"]
SIGNALS: tuple[Signal, ...] = ("support", "succinctness", "coverage", "inverse_violation_rate")


class RankedItem(BaseModel):
    """One mined rule's signal values plus whether it matches a ground-truth rule (a report label
    only, not something the ranking functions compute)."""

    key: str  # human-readable label (type/table/columns) for the report
    support: float
    succinctness: float  # 1 / number of columns the rule's `columns` field names
    coverage: float  # support / the rule's table row count; 0.0 when the row count is unknown
    violation_rate: float
    matches_ground_truth: bool


class SignalRanking(BaseModel):
    signal: Signal
    precision_at_k: dict[int, float]
    first_match_rank: int | None  # 1-based rank of the first ground-truth match, None if none
    reciprocal_rank_of_first_match: float


def _signal_value(item: RankedItem, signal: Signal) -> float:
    if signal == "inverse_violation_rate":
        return 1.0 - item.violation_rate
    if signal == "support":
        return item.support
    if signal == "succinctness":
        return item.succinctness
    return item.coverage


def rank_by_signal(
    items: Sequence[RankedItem], *, signal: Signal, k_values: Sequence[int]
) -> SignalRanking:
    """Sorts `items` descending by `signal` (stable: ties keep their original relative order) and
    reports precision@k for each `k` in `k_values`, plus the rank of the first ground-truth match
    in that ordering (lower is better; `None` when no item in `items` matches ground truth)."""
    ordered = sorted(items, key=lambda item: _signal_value(item, signal), reverse=True)

    precision_at_k = {}
    for k in k_values:
        top_k = ordered[:k]
        precision_at_k[k] = (
            sum(1 for item in top_k if item.matches_ground_truth) / len(top_k) if top_k else 0.0
        )

    first_match_rank = next(
        (rank for rank, item in enumerate(ordered, start=1) if item.matches_ground_truth), None
    )
    reciprocal = 1.0 / first_match_rank if first_match_rank is not None else 0.0

    return SignalRanking(
        signal=signal,
        precision_at_k=precision_at_k,
        first_match_rank=first_match_rank,
        reciprocal_rank_of_first_match=reciprocal,
    )


def compare_ranking_signals(
    items: Sequence[RankedItem], *, k_values: Sequence[int] = (5, 10, 20, 40)
) -> list[SignalRanking]:
    """One `SignalRanking` per signal in `SIGNALS`, over the same `items` (WS4 Part B)."""
    return [rank_by_signal(items, signal=signal, k_values=k_values) for signal in SIGNALS]


__all__ = [
    "Signal",
    "SIGNALS",
    "RankedItem",
    "SignalRanking",
    "rank_by_signal",
    "compare_ranking_signals",
]
