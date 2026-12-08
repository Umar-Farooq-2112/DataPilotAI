"""Unit tests for tools/kb_eval/rule_ranking.py (WS4 Part B): pure, no Postgres, no LLM gateway."""

from __future__ import annotations

from tools.kb_eval.rule_ranking import RankedItem, compare_ranking_signals, rank_by_signal


def test_rank_by_signal_support_perfect_ordering() -> None:
    """Ground-truth matches have the highest support: precision@k should be 1.0 at every k that
    fits inside the number of matches, and the first match should rank first."""
    items = [
        RankedItem(
            key="a", support=1000, succinctness=1.0, coverage=0.9, violation_rate=0.0,
            matches_ground_truth=True,
        ),
        RankedItem(
            key="b", support=900, succinctness=1.0, coverage=0.8, violation_rate=0.0,
            matches_ground_truth=True,
        ),
        RankedItem(
            key="c", support=10, succinctness=0.5, coverage=0.01, violation_rate=0.5,
            matches_ground_truth=False,
        ),
    ]
    ranking = rank_by_signal(items, signal="support", k_values=(1, 2, 3))
    assert ranking.precision_at_k == {1: 1.0, 2: 1.0, 3: 2 / 3}
    assert ranking.first_match_rank == 1
    assert ranking.reciprocal_rank_of_first_match == 1.0


def test_rank_by_signal_inverse_violation_rate_ranks_lowest_violations_first() -> None:
    items = [
        RankedItem(
            key="noisy", support=500, succinctness=1.0, coverage=0.5, violation_rate=0.3,
            matches_ground_truth=False,
        ),
        RankedItem(
            key="clean", support=500, succinctness=1.0, coverage=0.5, violation_rate=0.0,
            matches_ground_truth=True,
        ),
    ]
    ranking = rank_by_signal(items, signal="inverse_violation_rate", k_values=(1,))
    assert ranking.first_match_rank == 1
    assert ranking.precision_at_k[1] == 1.0


def test_rank_by_signal_no_ground_truth_match_has_no_rank() -> None:
    items = [
        RankedItem(
            key="a", support=100, succinctness=1.0, coverage=0.5, violation_rate=0.0,
            matches_ground_truth=False,
        )
    ]
    ranking = rank_by_signal(items, signal="support", k_values=(1,))
    assert ranking.first_match_rank is None
    assert ranking.reciprocal_rank_of_first_match == 0.0
    assert ranking.precision_at_k[1] == 0.0


def test_compare_ranking_signals_covers_all_four_signals() -> None:
    items = [
        RankedItem(
            key="a", support=100, succinctness=1.0, coverage=0.5, violation_rate=0.0,
            matches_ground_truth=True,
        )
    ]
    rankings = compare_ranking_signals(items, k_values=(1,))
    assert {r.signal for r in rankings} == {
        "support", "succinctness", "coverage", "inverse_violation_rate"
    }
