"""Unit tests for `core/builder/ranking.py` (SPEC-011 R4)."""

from core.builder import ranking


def test_feasibility_is_1_when_everything_confirmed_and_exact() -> None:
    assert ranking.feasibility() == 1.0


def test_feasibility_drops_for_unconfirmed_items() -> None:
    assert ranking.feasibility(all_confirmed=False) < ranking.feasibility(all_confirmed=True)


def test_feasibility_drops_for_approximate_evidence() -> None:
    assert ranking.feasibility(approximate=True) < ranking.feasibility(approximate=False)


def test_feasibility_drops_when_not_writable() -> None:
    assert ranking.feasibility(writable=False) < ranking.feasibility(writable=True)


def test_score_on_confirmed_exact_evidence_beats_unconfirmed_approximate() -> None:
    """R4/AC3: the same suggestion built on unconfirmed rules or approximate evidence scores
    lower than the one built on confirmed exact evidence."""
    confirmed_exact = ranking.combine(0.8, 0.9, ranking.feasibility())
    unconfirmed_approx = ranking.combine(
        0.8, 0.9, ranking.feasibility(all_confirmed=False, approximate=True)
    )
    assert confirmed_exact.total > unconfirmed_approx.total


def test_impact_from_share_grows_with_affected_share() -> None:
    small_share = ranking.impact_from_share(affected=5, total=1_000, role="fact")
    large_share = ranking.impact_from_share(affected=500, total=1_000, role="fact")
    assert large_share > small_share


def test_role_weight_orders_fact_above_dimension_above_lookup() -> None:
    fact = ranking.impact_from_share(affected=100, total=1_000, role="fact")
    dimension = ranking.impact_from_share(affected=100, total=1_000, role="dimension")
    lookup = ranking.impact_from_share(affected=100, total=1_000, role="lookup")
    assert fact > dimension > lookup


def test_impact_from_count_saturates() -> None:
    at_cap = ranking.impact_from_count(count=1_000, role="fact", saturation=500)
    over_cap = ranking.impact_from_count(count=5_000, role="fact", saturation=500)
    assert at_cap == over_cap


def test_combine_clamps_to_unit_range() -> None:
    parts = ranking.combine(2.0, -1.0, 0.5)
    assert parts.impact == 1.0
    assert parts.confidence == 0.0
    assert 0.0 <= parts.total <= 1.0
