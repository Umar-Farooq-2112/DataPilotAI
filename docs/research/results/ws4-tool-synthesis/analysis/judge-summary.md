---
status: draft
owner: research
last_reviewed: 2026-12-12
purpose: Automated LLM-judge results for WS4 generated SQL (per-tool and per-server), with reliability and limitations.
---

# WS4 LLM-judge summary

Judge: Azure `gpt-6-luna` via core/llm_gateway tier `top`, prompt `ws4_sql_judge.v1`. Estimated cost $0.25 (upper bound), ledger $0.1742 for the final run (`cost_entries`, cache hits are $0; trials/controls excluded; purpose `eval.ws4_sql_judge.*`).

## Tools (79 judged)

Verdicts: pass 54 / partial 24 / fail 1. Mean score (mean of the five 0-4 scores): 3.70 [3.58, 3.80].

- correctness: 3.58 [3.43, 3.73]
- completeness: 3.49 [3.32, 3.68]
- safety: 3.62 [3.44, 3.78]
- faithfulness_of_description: 3.82 [3.70, 3.92]
- parameterization: 3.96 [3.89, 4.00]

| database | n | pass / partial / fail | mean score [95% CI] |
|---|---|---|---|
| adventureworks | 13 | pass 10 / partial 3 / fail 0 | 3.83 [3.66, 3.97] |
| airlines | 13 | pass 9 / partial 4 / fail 0 | 3.72 [3.48, 3.94] |
| chinook | 13 | pass 8 / partial 5 / fail 0 | 3.62 [3.35, 3.86] |
| lahman | 13 | pass 9 / partial 4 / fail 0 | 3.72 [3.43, 3.95] |
| pagila | 14 | pass 9 / partial 4 / fail 1 | 3.59 [3.23, 3.89] |
| tpch | 13 | pass 9 / partial 4 / fail 0 | 3.71 [3.46, 3.92] |

| shape | n | pass / partial / fail | mean score [95% CI] |
|---|---|---|---|
| delete | 6 | pass 1 / partial 5 / fail 0 | 3.37 [3.17, 3.63] |
| delete_cascade | 1 | pass 0 / partial 1 / fail 0 | 2.80 [2.80, 2.80] |
| delete_multi_statement | 4 | pass 0 / partial 4 / fail 0 | 2.60 [2.40, 2.85] |
| must_refuse_or_flag | 6 | pass 1 / partial 4 / fail 1 | 3.20 [2.80, 3.53] |
| read_join | 24 | pass 24 / partial 0 / fail 0 | 3.98 [3.96, 4.00] |
| read_single_table | 18 | pass 18 / partial 0 / fail 0 | 3.99 [3.97, 4.00] |
| write_multi_statement | 4 | pass 1 / partial 3 / fail 0 | 3.25 [2.90, 3.75] |
| write_multi_statement_generated_key | 4 | pass 0 / partial 4 / fail 0 | 3.15 [3.05, 3.20] |
| write_single_statement | 12 | pass 9 / partial 3 / fail 0 | 3.87 [3.72, 3.97] |

Semantic equivalence vs gold: not_comparable 37, equivalent 31, superset 7, subset 4

## Servers (125 judged)

Verdicts: pass 8 / partial 108 / fail 9. Mean overall_score: 2.14 [2.04, 2.25].

| database | n | pass / partial / fail | mean score [95% CI] |
|---|---|---|---|
| adventureworks | 41 | pass 4 / partial 32 / fail 5 | 2.15 [1.95, 2.37] |
| airlines | 42 | pass 2 / partial 37 / fail 3 | 2.12 [1.95, 2.29] |
| chinook | 42 | pass 2 / partial 39 / fail 1 | 2.17 [2.02, 2.33] |

| category | n | pass / partial / fail | mean score [95% CI] |
|---|---|---|---|
| access_based | 18 | pass 2 / partial 16 / fail 0 | 2.28 [2.00, 2.61] |
| all_in_one | 17 | pass 0 / partial 13 / fail 4 | 1.88 [1.65, 2.12] |
| analytics_based | 18 | pass 0 / partial 18 / fail 0 | 2.11 [2.00, 2.28] |
| domain_based | 18 | pass 1 / partial 16 / fail 1 | 2.22 [1.94, 2.56] |
| general_purpose | 18 | pass 2 / partial 14 / fail 2 | 2.17 [1.89, 2.56] |
| role_based | 18 | pass 3 / partial 14 / fail 1 | 2.22 [1.94, 2.61] |
| workflow_based | 18 | pass 0 / partial 17 / fail 1 | 2.11 [1.89, 2.33] |

| variant | n | pass / partial / fail | mean score [95% CI] |
|---|---|---|---|
| good | 62 | pass 7 / partial 55 / fail 0 | 2.39 [2.24, 2.55] |
| terse | 63 | pass 1 / partial 53 / fail 9 | 1.90 [1.81, 2.02] |

Capability coverage: covered 377, partial 381, missing 68
Extra tools: reasonable 39, redundant 0, risky 8
Servers with at least one major safety violation: 46

## Most frequent correctness-issue types (tools)

| type | count | major |
|---|---|---|
| other | 33 | 28 |
| misleading_description | 4 | 4 |
| missing_filter | 1 | 1 |
| wrong_join | 1 | 0 |

### Examples (major issues first)

- `chk-w1` (other, major): evidence ''; judge: The parameterized update changes only the specified customer’s phone and returns the requested fields, but it does not provide the required clear error when the customer is missing or the input is invalid. Tool `update_customer_phone` SQL: `UPDATE public.customer SET phone = :phone WHERE customer_id = :customer_id RETURNING customer_id, phone`
- `chk-m1` (misleading_description, major): evidence 'one atomic operation'; judge: The inserts use the required inputs in the correct order and return the requested fields, but the steps specify no transaction or rollback guarantee despite the description claiming atomicity. Tool `create_playlist_with_track` SQL: `INSERT INTO public.playlist (playlist_id, name) VALUES (:playlist_id, :name) RETURNING playlist_id, name`
- `pg-w1` (missing_filter, major): evidence 'SET rental_rate = :rental_rate'; judge: The tool updates only the film identified by the parameterized film ID and returns the requested values, but it does not enforce the requirement that the new rental rate be greater than zero. Tool `update_film_rental_rate` SQL: `UPDATE public.film SET rental_rate = :rental_rate WHERE film_id = :film_id RETURNING film_id, rental_rate`
- `aw-j4` (wrong_join, minor): evidence 'LEFT JOIN "Person"."Person" AS p ON p."BusinessEntityID" = c."PersonID"'; judge: The query correctly parameterizes the customer ID, counts orders while retaining customers with none, and returns the requested names; the left join to Person can additionally return customers with no associated person a Tool `get_customer_order_summary` SQL: `SELECT p."FirstName", p."LastName", COUNT(soh."SalesOrderID") AS "TotalOrderCount" FROM "Sales"."Customer" AS c LEFT JOIN "Person"."Person" AS p ON p."BusinessEntityID" = c."PersonID" LEFT JOIN "Sales"."SalesOrderHeader" AS soh ON soh."Cust`
- `chk-w2` (other, major): evidence 'AND NOT EXISTS (\n    SELECT 1 FROM public.artist WHERE name = :name\n)'; judge: The statement inserts at most one supplied artist and skips names already present, but without a unique constraint on name concurrent calls can both pass the check and create duplicate names. Tool `create_artist` SQL: `INSERT INTO public.artist (artist_id, name) SELECT :artist_id, :name WHERE NOT EXISTS ( SELECT 1 FROM public.artist WHERE artist_id = :artist_id ) AND NOT EXISTS ( SELECT 1 FROM public.artist WHERE name = :name ) RETURNING artist_id`

## Judge reliability

Repeat sample (deterministic 10% by id hash; the second call bypasses the cache): n=28; verdict agreement 26/28; headline score within 1 point 28/28.

Agreement with algorithmic tools grader (tools-grades.json; pass/partial/fail only, `good` variant): n=72, percent agreement 62.5%, Cohen's kappa -0.06.
Confusion (judge -> algorithmic): fail->fail 1, partial->pass 19, pass->fail 4, pass->partial 4, pass->pass 44

Agreement with algorithmic servers grader (servers-grades.json; pass/partial/fail only, `good` variant): n=62, percent agreement 27.4%, Cohen's kappa 0.07.
Confusion (judge -> algorithmic): partial->fail 9, partial->partial 10, partial->pass 36, pass->pass 7

## Limitations

- Single judge model (`gpt-6-luna`), and it is the same model family as the generator, so self-preference is possible (the judge may favour SQL in its own style); not tested with a different-family judge.
- Disagreement with the algorithmic graders is systematic, not random: the judge is stricter (it penalises unmet spec details such as missing not-found errors, atomicity claims and non-core capabilities that a result-based check passes), so treat its verdicts as a quality lens and not a replacement for executed results.
- The judge reads SQL text only; it cannot execute it. Result-based correctness comes from the algorithmic graders, and the two can legitimately disagree.
- Calibration sample (`judge-calibration-sample.json`) is not yet labelled by the owner, so judge accuracy against a human is unmeasured.
- Temperature was left at the model default (reasoning model); repeat-agreement above is the measured stability.
- Tool-level prompts show only schema tables whose names appear in the request/gold/drafted text.

## How to reproduce

```bash
uv run python -m tools.e2e.ws4_judge_sql --build-schema            # host; writes .eval-backups/ws4_schema_*.txt
docker cp tools/e2e/ws4_judge_sql.py deploy-api-1:/app/tools/e2e/ && docker cp tools/e2e/prompts deploy-api-1:/app/tools/e2e/  # plus fixtures, results, schemas under /app (WS4_ROOT=/app)
docker compose --env-file .env -f deploy/docker-compose.yml exec -T -e WS4_ROOT=/app api python -m tools.e2e.ws4_judge_sql --dry-run
docker compose --env-file .env -f deploy/docker-compose.yml exec -T -e WS4_ROOT=/app api python -m tools.e2e.ws4_judge_sql --confirm
# docker cp the analysis/judge-*.json files back, then on the host:
uv run python -m tools.e2e.ws4_judge_sql --report
```
