---
status: draft
owner: research
last_reviewed: 2026-12-12
purpose: Hand-written findings embedded in servers-summary.md.
---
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
