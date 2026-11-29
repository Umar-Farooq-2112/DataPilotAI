"""Unit tests for `core/analyzer/rules/models.py` (SPEC-008 R7/R10): every rule type's exact
params schema, and that an invalid params object is rejected (R10's 422)."""

from datetime import UTC, datetime

import pytest

from core.analyzer.rules.models import (
    InvalidRuleParams,
    RuleEvidence,
    confidence_from_evidence,
    validate_rule_params,
)


def test_allowed_values_params() -> None:
    model = validate_rule_params("allowed_values", {"values": ["pending", "paid"]})
    assert model.model_dump() == {"values": ["pending", "paid"]}


def test_range_params_requires_a_bound() -> None:
    with pytest.raises(InvalidRuleParams):
        validate_rule_params("range", {})
    model = validate_rule_params("range", {"min": 0, "min_exclusive": True})
    assert model.model_dump()["min"] == 0


def test_unique_params_accepts_one_or_two_columns() -> None:
    validate_rule_params("unique", {"columns": ["email"]})
    validate_rule_params("unique", {"columns": ["a", "b"]})
    with pytest.raises(InvalidRuleParams):
        validate_rule_params("unique", {"columns": ["a", "b", "c"]})


def test_not_null_params_conditional_form() -> None:
    model = validate_rule_params(
        "not_null", {"when": {"column": "status", "in": ["shipped", "delivered"]}}
    )
    assert model.model_dump(by_alias=True)["when"]["in"] == ["shipped", "delivered"]


def test_status_transition_params() -> None:
    params = {
        "history": {
            "table": "order_status_history",
            "entity_column": "order_id",
            "time_column": "changed_at",
            "from_column": "from_status",
            "to_column": "to_status",
        },
        "target": {"table": "orders", "column": "status"},
        "allowed": [["pending", "paid"], ["paid", "shipped"]],
    }
    model = validate_rule_params("status_transition", params)
    assert model.model_dump()["allowed"] == [("pending", "paid"), ("paid", "shipped")]


def test_status_transition_params_requires_a_history_shape() -> None:
    params = {
        "history": {
            "table": "order_status_history",
            "entity_column": "order_id",
            "time_column": "changed_at",
        },
        "target": {"table": "orders", "column": "status"},
        "allowed": [["pending", "paid"]],
    }
    with pytest.raises(InvalidRuleParams):
        validate_rule_params("status_transition", params)


def test_column_comparison_params() -> None:
    params = {
        "left": {"table": "refunds", "column": "amount"},
        "op": "<=",
        "right": {"table": "payments", "column": "amount"},
    }
    model = validate_rule_params("column_comparison", params)
    assert model.model_dump()["op"] == "<="


def test_column_comparison_params_via_at_most_two_hops() -> None:
    hop = {"from": {"table": "a", "column": "x"}, "to": {"table": "b", "column": "y"}}
    params = {
        "left": {"table": "a", "column": "amt"},
        "op": "<=",
        "right": {"table": "c", "column": "amt"},
        "via": [hop, hop, hop],
    }
    with pytest.raises(InvalidRuleParams):
        validate_rule_params("column_comparison", params)


def test_invalid_type_rejected() -> None:
    with pytest.raises(InvalidRuleParams):
        validate_rule_params("not_a_type", {})  # type: ignore[arg-type]


def test_confidence_scales_with_support_and_violation_rate() -> None:
    low_support = RuleEvidence(
        support=10, violations=0, violation_rate=0.0, checked_at=datetime.now(UTC)
    )
    high_support = RuleEvidence(
        support=5_000, violations=0, violation_rate=0.0, checked_at=datetime.now(UTC)
    )
    assert confidence_from_evidence(low_support) < confidence_from_evidence(high_support)
    assert confidence_from_evidence(high_support) == pytest.approx(1.0)

    some_violations = RuleEvidence(
        support=5_000, violations=50, violation_rate=0.01, checked_at=datetime.now(UTC)
    )
    assert confidence_from_evidence(some_violations) == pytest.approx(0.99)
