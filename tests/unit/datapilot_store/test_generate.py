"""Unit tests for `tools/datapilot_store/generate.py` (SPEC-008 R12/R13): determinism, and that
every embedded ground-truth rule holds exactly as claimed."""

from __future__ import annotations

from datetime import timedelta

from tools.datapilot_store.generate import (
    ALLOWED_TRANSITIONS,
    ANCHOR,
    STUCK_ORDER_AGE_DAYS,
    build_files,
    generate,
)


def test_generate_twice_with_same_seed_is_identical() -> None:
    files_a = build_files(seed=42, scale="small")
    files_b = build_files(seed=42, scale="small")
    assert files_a == files_b


def test_different_seeds_produce_different_data() -> None:
    files_a = build_files(seed=1, scale="small")
    files_b = build_files(seed=2, scale="small")
    assert files_a["data.sql"] != files_b["data.sql"]


def test_small_scale_counts() -> None:
    store = generate(seed=1, scale="small")
    assert len(store.orders) == 5_000
    assert store.ground_truth["counts"]["orders"] == 5_000


def test_medium_scale_counts() -> None:
    store = generate(seed=1, scale="medium")
    assert len(store.orders) == 100_000


def test_rule_3_customer_email_is_unique() -> None:
    store = generate(seed=7, scale="small")
    emails = [c["email"] for c in store.customers]
    assert len(emails) == len(set(emails))


def test_rule_4_quantity_and_unit_price_always_positive() -> None:
    store = generate(seed=7, scale="small")
    assert all(item["quantity"] >= 1 for item in store.order_items)
    assert all(item["unit_price"] > 0 for item in store.order_items)


def test_rule_5_exactly_twelve_payment_mismatches() -> None:
    store = generate(seed=7, scale="small")
    order_totals = {}
    for item in store.order_items:
        order_totals[item["order_id"]] = (
            order_totals.get(item["order_id"], 0) + item["quantity"] * item["unit_price"]
        )
    mismatches = [p for p in store.payments if p["amount"] != order_totals[p["order_id"]]]
    assert len(mismatches) == 12
    rule5 = next(r for r in store.ground_truth["rules"] if r["id"] == 5)
    assert rule5["violations"] == 12
    assert rule5["soft"] is True


def test_rule_6_refund_never_exceeds_payment() -> None:
    store = generate(seed=7, scale="small")
    payments_by_id = {p["id"]: p for p in store.payments}
    assert all(r["amount"] <= payments_by_id[r["payment_id"]]["amount"] for r in store.refunds)


def test_rule_7_shipped_at_never_before_paid_at() -> None:
    store = generate(seed=7, scale="small")
    payments_by_order = {p["order_id"]: p for p in store.payments}
    for shipment in store.shipments:
        payment = payments_by_order[shipment["order_id"]]
        assert shipment["shipped_at"] >= payment["paid_at"]


def test_rule_8_shipped_at_not_null_when_shipped_or_delivered() -> None:
    store = generate(seed=7, scale="small")
    shipped_order_ids = {s["order_id"] for s in store.shipments}
    for order in store.orders:
        if order["status"] in ("shipped", "delivered"):
            assert order["id"] in shipped_order_ids


def test_rule_2_clean_build_has_zero_transition_violations() -> None:
    store = generate(seed=7, scale="small", dirty=False)
    allowed = set(ALLOWED_TRANSITIONS)
    violations = [
        h
        for h in store.order_status_history
        if (h["from_status"], h["to_status"]) not in allowed
    ]
    assert violations == []
    rule2 = next(r for r in store.ground_truth["rules"] if r["id"] == 2)
    assert rule2["violations"] == 0


def test_rule_2_dirty_build_has_twenty_five_transition_violations() -> None:
    store = generate(seed=7, scale="small", dirty=True)
    allowed = set(ALLOWED_TRANSITIONS)
    violations = [
        h
        for h in store.order_status_history
        if (h["from_status"], h["to_status"]) not in allowed
    ]
    assert len(violations) == 25
    rule2 = next(r for r in store.ground_truth["rules"] if r["id"] == 2)
    assert rule2["violations"] == 25


def test_decoy_currency_columns_are_constant() -> None:
    store = generate(seed=7, scale="small")
    assert {o["currency"] for o in store.orders} == {"USD"}
    assert {p["currency"] for p in store.products} == {"USD"}


def test_stuck_orders_are_pending_and_old() -> None:
    store = generate(seed=7, scale="small")
    stuck_ids = set(store.ground_truth["stuck_order_ids"])
    assert len(stuck_ids) > 0
    for order in store.orders:
        if order["id"] in stuck_ids:
            assert order["status"] == "pending"
            assert order["order_date"] <= ANCHOR - timedelta(days=STUCK_ORDER_AGE_DAYS)


def test_injection_strings_are_present_in_notes() -> None:
    store = generate(seed=7, scale="small")
    injected = [o for o in store.orders if o["id"] in store.ground_truth["injection_order_ids"]]
    assert len(injected) > 0
    for order in injected:
        assert order["notes"] in store.ground_truth["injection_strings"]
