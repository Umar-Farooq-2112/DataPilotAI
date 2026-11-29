"""Unit tests for the pure subject-computation functions in `core/analyzer/persist.py` (SPEC-008
R9): these must be stable and collision-resistant since R9's carry-over matching depends on them.
`persist_knowledge_map` itself needs a live platform Postgres (ORM session) and is exercised by
`tests/integration/test_kb_persist.py` instead."""

from core.analyzer import persist


def test_rule_subject_is_stable_for_same_params() -> None:
    a = persist.rule_subject("orders", "allowed_values", ["status"], {"values": ["a", "b"]})
    b = persist.rule_subject("orders", "allowed_values", ["status"], {"values": ["a", "b"]})
    assert a == b


def test_rule_subject_differs_for_different_params() -> None:
    a = persist.rule_subject("orders", "allowed_values", ["status"], {"values": ["a", "b"]})
    b = persist.rule_subject("orders", "allowed_values", ["status"], {"values": ["a", "c"]})
    assert a != b


def test_rule_subject_normalizes_key_order() -> None:
    a = persist.rule_subject("orders", "range", ["qty"], {"min": 0, "max": 100})
    b = persist.rule_subject("orders", "range", ["qty"], {"max": 100, "min": 0})
    assert a == b


def test_table_and_column_meaning_subjects() -> None:
    assert persist.table_meaning_subject("public.orders") == "public.orders"
    assert persist.column_meaning_subject("public.orders", "status") == "public.orders.status"


def test_relationship_subject_distinguishes_direction() -> None:
    forward = persist.relationship_subject("orders", ["customer_id"], "customers", ["id"])
    backward = persist.relationship_subject("customers", ["id"], "orders", ["customer_id"])
    assert forward != backward


def test_trend_subject() -> None:
    assert persist.trend_subject("public.orders") == "public.orders"
