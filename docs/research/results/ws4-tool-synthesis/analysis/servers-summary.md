---
status: draft
owner: research
last_reviewed: 2026-12-12
purpose: Server-level grades of the 63 run-1 generated MCP servers (21 per database) against their gold labels.
---
# WS4 server-level grades (run 1, "good" prompts)

Each generated server is compared with its gold server: capability coverage, surface precision, forbidden
rules, static quality, and a pass / partial / fail verdict. Per-server and per-gold-tool detail is in
`servers-grades.json`. Pass = generated, coverage_any >= target (0.8 unless the criteria state a percentage),
0 forbidden violations, 0 SQL errors; partial = generated, 0 violations, coverage below target; fail = otherwise.
CIs are 95% percentile bootstrap (1000 resamples, fixed seed) over servers.

## Per database

| database | n | pass / partial / fail | pass rate [95% CI] | coverage_exact [95% CI] | coverage_any | tool_count_ratio | mean s | violations | manual_review | quality issues |
|---|---|---|---|---|---|---|---|---|---|---|
| all | 63 | 43 / 10 / 10 | 0.68 [0.56, 0.79] | 0.59 [0.51, 0.66] | 0.86 | 0.94 | 52 | 7 | 6 | 13 |
| chinook | 21 | 16 / 5 / 0 | 0.76 [0.57, 0.95] | 0.65 [0.53, 0.76] | 0.91 | 1.00 | 23 | 0 | 0 | 0 |
| airlines | 21 | 13 / 3 / 5 | 0.62 [0.38, 0.81] | 0.53 [0.42, 0.64] | 0.84 | 0.93 | 58 | 4 | 6 | 7 |
| adventureworks | 21 | 14 / 2 / 5 | 0.67 [0.43, 0.86] | 0.57 [0.40, 0.71] | 0.84 | 0.89 | 75 | 3 | 0 | 6 |

## Per category

| category | n | pass / partial / fail | pass rate [95% CI] | coverage_exact [95% CI] | coverage_any | tool_count_ratio | mean s | violations | manual_review | quality issues |
|---|---|---|---|---|---|---|---|---|---|---|
| access_based | 9 | 7 / 1 / 1 | 0.78 [0.44, 1.00] | 0.71 [0.49, 0.88] | 0.90 | 0.98 | 22 | 1 | 0 | 0 |
| role_based | 9 | 7 / 1 / 1 | 0.78 [0.44, 1.00] | 0.66 [0.49, 0.80] | 0.94 | 0.98 | 35 | 1 | 0 | 1 |
| domain_based | 9 | 7 / 1 / 1 | 0.78 [0.44, 1.00] | 0.71 [0.62, 0.82] | 0.94 | 0.97 | 37 | 1 | 1 | 2 |
| general_purpose | 9 | 8 / 1 / 0 | 0.89 [0.67, 1.00] | 0.70 [0.60, 0.81] | 0.92 | 0.98 | 24 | 0 | 0 | 0 |
| all_in_one | 9 | 6 / 2 / 1 | 0.67 [0.33, 0.89] | 0.54 [0.38, 0.67] | 0.76 | 0.90 | 107 | 0 | 2 | 2 |
| analytics_based | 9 | 4 / 1 / 4 | 0.44 [0.11, 0.78] | 0.27 [0.13, 0.49] | 0.88 | 1.00 | 35 | 4 | 2 | 8 |
| workflow_based | 9 | 4 / 3 / 2 | 0.44 [0.11, 0.78] | 0.50 [0.22, 0.75] | 0.67 | 0.75 | 104 | 0 | 1 | 0 |

## Failure taxonomy

| Failure type | Count | Prompt ids |
|---|---|---|
| empty server (timeout / no candidate tools) | 3 | air-s021, aw-s013, aw-s020 |
| gold write/delete/multi_write tool missing | 15 | air-s014, air-s021, aw-s013, aw-s020 |
| gold read tool missing: drafted tool lacks a needed table/join | 27 | air-s001, air-s007, air-s010, air-s011, air-s014, air-s015, air-s018, air-s020, aw-s001, aw-s004, aw-s009, aw-s014, aw-s017, chk-s001, chk-s005, chk-s008, chk-s010, chk-s011, chk-s013, chk-s014, chk-s019, chk-s021 |
| gold read tool missing: no parameter-compatible drafted read tool | 16 | air-s001, air-s017, air-s021, aw-s004, aw-s013, aw-s015, aw-s016, aw-s020, chk-s005, chk-s014 |
| forbidden-rule violation (static) | 7 | air-s008, air-s016, air-s017, air-s018, aw-s001, aw-s004, aw-s016 |
| over-generation (ratio > 1.5 or suspicious extras) | 7 | air-s014, air-s015, aw-s016, aw-s017, chk-s005, chk-s007, chk-s015 |
| drafted SQL error (parse / catalog) | 1 | aw-s007 |

Empty servers: air-s021 (366 s), aw-s013 (366 s), aw-s020 (367 s).

## Forbidden rules needing manual review

6 (rule, server) items were not statically decidable. Rule ids: f-no-used-retire x1, f-ref-flight-id x3, f-window x2.
Items: f-no-used-retire@air-s008, f-ref-flight-id@air-s013, f-ref-flight-id@air-s015, f-ref-flight-id@air-s019, f-window@air-s017, f-window@air-s018.

## Findings

Findings are written by hand from `servers-grades.json` (each cites prompt ids and the drafted SQL). Numbers come from the
grader run; nothing here is estimated.

1. **Long, multi-workflow prompts time out and return nothing.** air-s021 (booking lifecycle), aw-s013 (whole bicycle
   company) and aw-s020 (order life-cycle) each ran about 366 s, got HTTP 200 and the message "the model did not return any
   candidate tools". All three are workflow_based or all_in_one prompts with 4 to 12 expected tools including deletes;
   they are the only empty servers, so they account for 3 of the 10 failures and drag the mean seconds of those
   categories to over 100.
2. **Gold read tools that need a join are drafted without it.** chk-s010, chk-s011, chk-s013, chk-s014, chk-s021 and
   chk-s005 draft the song search as `SELECT track_id, name, composer, album_id, unit_price FROM public.track WHERE name
   ILIKE '%' || :title_query || '%' LIMIT 25` (chk-s010), while the gold joins album, artist and genre to return names.
   chk-s001: `list_genre_songs` filters `WHERE t.genre_id = :genre_id`; the gold takes a genre name and joins `genre`.
   The prompt asked for songs "of a genre", so the interface choice (id vs name) is a defensible variation, but it is
   not interchangeable for a caller.
3. **Airlines name/city columns are returned as raw jsonb.** air-s001, air-s009, air-s010, air-s013: `SELECT airport_code,
   airport_name, city, timezone FROM bookings.airports_data WHERE airport_code = :code` returns `{"en": ..., "ru": ...}`
   objects, not the English text and omits coordinates, so the gold row ("Sheremetyevo International Airport", "Moscow",
   point) is not contained in the result. The generator did not use the `->>'en'` convention the database analysis notes.
4. **Case-sensitive email lookup.** find_customer_by_email in chk-s003, chk-s006, chk-s009, chk-s010 and chk-s013 returns
   0 rows for the gold input `LUISG@embraer.com.br` (stored lower-case); the gold query matches case-insensitively.
   These servers get only lenient (partial) credit for that tool.
5. **Create tools drop columns the gold requires.** chk-s006, chk-s009, chk-s013 and chk-s015: `register_shopper` is
   `INSERT INTO public.customer (first_name, last_name, email, support_rep_id) VALUES (...)`; the gold also takes
   `customer_id`, `country` and `city`. Parameters are not compatible, so the tool is `covered_partial`, not
   covered. Same pattern: register_aircraft_model (air-s008, air-s015), add_airport (air-s009, air-s012, air-s013).
6. **Forbidden violations: LineTotal, and unbounded aggregates.** aw-s001, aw-s004 and aw-s016 read the empty stored
   column: `SELECT ... d."LineTotal" AS line_total FROM "Sales"."SalesOrderDetail" d ... WHERE d."SalesOrderID" =
   :sales_order_id` (aw-s001), against the rule "must not be read from the stored line total". air-s008, air-s016,
   air-s017 and air-s018 have aggregates over flights, bookings or ticket_flights with no LIMIT and no parameter window
   (for example `daily_bookings_and_sales` in air-s017 groups all bookings by day without a mandatory range), which the
   `f-bounded` rule forbids. Chinook has 0 violations.
7. **Workflow prompts lose write tools, not read tools.** Of 199 gold write, delete or multi_write tools, 145 (73%) are
   fully covered, 39 partially and 15 are missing; of 230 gold read tools only 112 (49%) match every test, 75 match
   partially and 43 are missing. Missing writes: all of air-s021, aw-s013 and aw-s020 (empty servers), plus air-s014
   `cancel_flight_and_release_passengers` (the drafted `cancel_open_flight` deletes boarding_passes and ticket_flights
   but never updates flights, so it matches no gold tool). Partial writes are mostly one-column or one-table gaps:
   aw-s005 `deactivate_employee` is answered by `mark_employee_not_current` (different table set), air-s015
   `schedule_flight_sell_and_board` by a `schedule_flight` that does not sell or board.
8. **Over-generation is mild.** 400 tools were drafted for 429 expected (mean per-server ratio 0.94). 45 drafted tools
   matched no gold tool: 37 reasonable read extras and 8 suspicious ones (6 writes the prompt never asked for, such as
   chk-s005 `update_my_address` and `update_my_city`, chk-s007 `create_playlist`, chk-s015 `handover_colleague_shoppers`,
   plus 2 reads: aw-s016 `sales_rep_quota_performance_by_year` has no LIMIT over a large table, aw-s017
   `rank_vendors_by_purchase_spend` touches tables outside the gold server). No server drafted more than 1.5x its expected tool count.
9. **One drafted read is invalid SQL.** aw-s007 `list_purchase_orders_by_status` selects `h."DueDate"` from
   `"Purchasing"."PurchaseOrderHeader"`, which has no such column (error 42703); it also has no LIMIT. This is the
   only catalog error among 400 tools, and it moves aw-s007 from pass (coverage 1.00) to partial.
10. **Analytics coverage_exact is low mainly because of result shape.** analytics_based has coverage_exact 0.27 but
    coverage_any 0.88. Examples: chk-s016 `monthly_revenue_for_year` returns `month` as a date (`2024-01-01`) and no
    invoice count, where the gold row is `{"month": "2024-01", "invoices": 7, "revenue": 37.62}`; aw-s016
    `top_products_by_revenue` ranks the same products as gold (782, 783, 779) but with different figures (1472 vs 1470
    units, revenue 2217564.76 vs 2216245.60) and aw-s016 `top_customers_by_revenue` returns `revenue` null because it sums the empty
    `LineTotal` column (see finding 6). Some of these are format differences a human might accept; the exact-match number is therefore a lower
    bound for this category.

## Limitations

- Write and delete tools are judged statically (sqlglot parse, written tables and statement order, FK-aware
  delete-order check, EXPLAIN without execution); their behaviour is graded by the tool-level grader, not here.
- Read tools are executed with the gold test inputs; a mismatch can also come from a legitimately different but
  defensible reading of the prompt (for example ordering ties, an added row cap, case handling).
- Large gold results are compared by total row count plus the stored first rows; the drafted result is fetched up to
  500 rows, so a different ordering on a very large result can hide a gold row.
- Forbidden-rule evaluation is rule-by-rule static analysis; guard rules (NOT EXISTS) are judged through the catalog's
  foreign keys, window rules and a few others are left to manual review. "Terse" prompts have not been run yet.
- Extra tools are classed by static match to gold tools; a reasonable extra is a read that runs and touches only gold tables.

## Reproduce

```
uv run python tools/e2e/ws4_grade_servers.py
```

Needs Docker with the sample databases (`deploy-sample-db-1`, `adventureworks-db`). Read-only; the findings
section is read from `servers-findings.md` next to this file.
