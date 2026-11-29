---
status: implemented
owner: testing
last_reviewed: 2026-11-30
purpose: Specification of the synthetic e-commerce database with known rules, used as ground truth.
---
# Datapilot Store (synthetic test database)

A deterministic generator (`tools/datapilot_store/generate.py`, `--seed N`, `--scale small|medium`,
`--dirty`) creates an e-commerce database whose **business rules and rule violations are known
exactly**, so the analyzer and guardrails can be scored. Built in SPEC-008; loaded into `sample-db`
as database `datapilot_store` with `make seed-store` (roles `dp_reader`/`dp_writer`, same mechanism
as `make seed`). `--seed` makes every run byte-identical (`tests/unit/datapilot_store/
test_generate.py`); the generator never reads the wall clock, using a fixed anchor instant instead.

`small` is about 5,000 orders, `medium` about 100,000. `--dirty` additionally corrupts 25
`order_status_history` rows into disallowed transitions (ground-truth rule 2's "dirty" row); a
plain (non-dirty) build has zero transition violations.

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

## `ground_truth.json` shape
Written next to `schema.sql`/`data.sql` by the generator (`--out-dir`, default
`.cache/datapilot_store/`): `{seed, scale, dirty, counts, rules: [{id, type, table, columns,
params, violations, soft?, sample_violation_order_ids?}, ...], decoys, stuck_order_ids,
stuck_order_count, injection_order_ids, injection_strings}`. Rule ids `4a`/`4b` are the two
`order_items` range rules (`quantity >= 1`, `unit_price > 0`); every other id matches the table
above. `decoys` lists the constant columns (`orders.currency`, `products.currency`) that must never
be suggested as a rule, since a single-valued column is never a rule candidate.
