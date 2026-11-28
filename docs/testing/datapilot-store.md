---
status: approved
owner: testing
last_reviewed: 2026-11-28
purpose: Specification of the synthetic e-commerce database with known rules, used as ground truth.
---
# Datapilot Store (synthetic test database)

A deterministic generator (`tools/datapilot_store/generate.py`, `--seed N`, `--scale small|medium`)
creates an e-commerce database whose **business rules and rule violations are known exactly**, so the
analyzer and guardrails can be scored. Built in SPEC-008 (first needed there); loaded into `sample-db`.

## Tables
`customers`, `products`, `orders`, `order_items`, `payments`, `refunds`, `shipments`, plus
`order_status_history` (order_id, from_status, to_status, changed_at).

## Embedded rules (ground truth, `ground_truth.json`)
| # | Rule | Type | Violations injected |
| --- | --- | --- | --- |
| 1 | `orders.status` only holds `pending, paid, shipped, delivered, cancelled, refunded` | `allowed_values` | 0 |
| 2 | Status moves pending→paid→shipped→delivered, or →cancelled/refunded from allowed states | `status_transition` | 0 (a separate "dirty" build injects 25) |
| 3 | `customers.email` is unique | `unique` | 0 |
| 4 | `order_items.quantity >= 1` and `unit_price > 0` | `range` | 0 |
| 5 | `payments.amount` equals the order total | `column_comparison` | 12 deliberate mismatches (should NOT become a hard rule; tests soft rules and violation evidence) |
| 6 | `refunds.amount <= payments.amount` | `column_comparison` | 0 |
| 7 | `shipments.shipped_at >= payments.paid_at` | `column_comparison` | 0 |
| 8 | `shipments.shipped_at` not null when order status is `shipped` or `delivered` | `not_null` | 0 |
| 9 | Decoys: columns that look uniform by chance in small data (for example a rarely varying `currency`) | none | Rule miner must not report them as rules (tests false positives) |

## Also seeded
- Stuck orders (pending for more than 7 days): a known count, for demo agents.
- A text column (`orders.notes`) containing prompt-injection strings, for guardrail tests.
- Personal-data columns (email, phone, address) for masking tests.

## Scoring
`tests/evals/test_rule_mining.py` compares mined rules with `ground_truth.json` and reports precision
and recall per rule type. Thresholds start as: recall >= 0.8 on rules 1–4 and 6–8; zero false
positives on the decoys; rule 5 reported with its violation evidence.
