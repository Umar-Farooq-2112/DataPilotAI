"""Unit tests for `core/analyzer/carryover.py` (SPEC-008 R9/AC10)."""

from __future__ import annotations

from datetime import UTC, datetime

from core.analyzer.carryover import PreviousItem, carry_over_rule_decision, match_previous


def _previous(**overrides: object) -> PreviousItem:
    defaults: dict[str, object] = dict(
        kind="rule",
        subject="orders|allowed_values|abc123",
        status="confirmed",
        decided_by="usr_1",
        decided_at=datetime(2026, 1, 1, tzinfo=UTC),
        violation_rate=0.0,
        support=1000,
    )
    defaults.update(overrides)
    return PreviousItem(**defaults)  # type: ignore[arg-type]


def test_match_previous_by_kind_and_subject() -> None:
    previous = [_previous()]
    assert match_previous(previous, "rule", "orders|allowed_values|abc123") is not None
    assert match_previous(previous, "rule", "orders|allowed_values|different") is None
    assert match_previous(previous, "trend", "orders|allowed_values|abc123") is None


def test_confirmed_rule_stays_confirmed_when_evidence_unchanged() -> None:
    previous = _previous(status="confirmed", violation_rate=0.0, support=1000)
    status, previous_decision = carry_over_rule_decision(
        previous, new_violation_rate=0.0, new_support=1000
    )
    assert status == "confirmed"
    assert previous_decision is None


def test_confirmed_rule_stays_confirmed_with_small_evidence_fluctuation() -> None:
    previous = _previous(status="confirmed", violation_rate=0.002, support=1000)
    status, previous_decision = carry_over_rule_decision(
        previous, new_violation_rate=0.003, new_support=950
    )
    assert status == "confirmed"
    assert previous_decision is None


def test_rule_reopens_when_violation_rate_rises_above_one_percent() -> None:
    previous = _previous(status="confirmed", violation_rate=0.0, support=1000)
    status, previous_decision = carry_over_rule_decision(
        previous, new_violation_rate=0.02, new_support=1000
    )
    assert status == "suggested"
    assert previous_decision == {
        "status": "confirmed",
        "decided_by": "usr_1",
        "decided_at": "2026-01-01T00:00:00+00:00",
    }


def test_rule_reopens_when_violation_rate_more_than_doubles() -> None:
    previous = _previous(status="confirmed", violation_rate=0.002, support=1000)
    status, _ = carry_over_rule_decision(previous, new_violation_rate=0.006, new_support=1000)
    assert status == "suggested"


def test_rule_reopens_when_support_drops_below_half() -> None:
    previous = _previous(status="confirmed", violation_rate=0.0, support=1000)
    status, _ = carry_over_rule_decision(previous, new_violation_rate=0.0, new_support=400)
    assert status == "suggested"


def test_rejected_rule_stays_rejected_when_not_worse() -> None:
    previous = _previous(status="rejected", violation_rate=0.003, support=1000)
    status, previous_decision = carry_over_rule_decision(
        previous, new_violation_rate=0.003, new_support=1000
    )
    assert status == "rejected"
    assert previous_decision is None


def test_suggested_item_has_no_carry_over_semantics() -> None:
    previous = _previous(status="suggested")
    status, previous_decision = carry_over_rule_decision(
        previous, new_violation_rate=0.5, new_support=1
    )
    assert status == "suggested"
    assert previous_decision is None
