"""Unit tests for `classify()` in tools/kb_eval/ws4_llm_judge.py (WS4 Part C item 1's LLM-judge
rubric): pure function, no Postgres, no LLM gateway call."""

from __future__ import annotations

from tools.kb_eval.ws4_llm_judge import classify


def _rule(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "type": "not_null",
        "table": "public.customers",
        "columns": ["email"],
        "params": {},
        "support": 1000,
        "violation_rate": 0.0,
        "table_row_count": 1000,
    }
    base.update(overrides)
    return base


def test_not_null_on_base_table_is_meaningful() -> None:
    label, reason = classify(_rule())
    assert label == "meaningful"
    assert "email" in reason


def test_not_null_on_pagila_view_is_unsure() -> None:
    label, _reason = classify(_rule(table="public.film_list", columns=["title"]))
    assert label == "unsure"


def test_unique_on_payment_date_partition_is_not_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="unique",
            table="public.payment_p2022_03",
            columns=["payment_date"],
            params={"columns": ["payment_date"]},
        )
    )
    assert label == "not_meaningful"


def test_unique_on_business_key_is_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="unique",
            table="public.payment_p2022_03",
            columns=["payment_id"],
            params={"columns": ["payment_id"]},
        )
    )
    assert label == "meaningful"


def test_range_rule_is_meaningful() -> None:
    label, _reason = classify(
        _rule(type="range", table="public.film", columns=["length"], params={"min": 0})
    )
    assert label == "meaningful"


def test_column_comparison_across_payment_partitions_is_not_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="column_comparison",
            table="public.payment_p2022_01",
            columns=["payment_date"],
            params={
                "op": "<=",
                "left": {"table": "public.payment_p2022_01", "column": "payment_date"},
                "right": {"table": "public.payment_p2022_07", "column": "payment_date"},
            },
        )
    )
    assert label == "not_meaningful"


def test_column_comparison_tiny_table_is_not_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="column_comparison",
            table="public.employees",
            columns=["birth_date"],
            table_row_count=9,
            params={
                "op": "<=",
                "left": {"table": "public.employees", "column": "birth_date"},
                "right": {"table": "public.orders", "column": "required_date"},
            },
        )
    )
    assert label == "not_meaningful"


def test_column_comparison_pricing_invariant_is_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="column_comparison",
            table="public.order_details",
            columns=["unit_price"],
            params={
                "op": "<=",
                "left": {"table": "public.order_details", "column": "unit_price"},
                "right": {"table": "public.products", "column": "unit_price"},
            },
        )
    )
    assert label == "meaningful"


def test_column_comparison_same_table_lifecycle_is_meaningful() -> None:
    label, _reason = classify(
        _rule(
            type="column_comparison",
            table="public.orders",
            columns=["order_date"],
            params={
                "op": "<=",
                "left": {"table": "public.orders", "column": "order_date"},
                "right": {"table": "public.orders", "column": "required_date"},
            },
        )
    )
    assert label == "meaningful"
