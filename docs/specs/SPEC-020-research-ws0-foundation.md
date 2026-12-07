---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: WS0 of the research upgrade track - run the analyzer pipeline end to end, freeze a baseline, build the generic eval runner every later workstream reuses.
---
# SPEC-020: Research WS0 - foundation (run it, freeze it, measure it)

**Status:** approved (by owner, 2026-12-08)
**Depends on:** SPEC-008 (knowledge map), SPEC-004 (LLM gateway)
**Modules touched:** `tools/kb_eval` (new), `tools/datapilot_store`, `tests/evals`,
`core/common/settings.py`, `Makefile`, `docs/research/`

Research workstream. Follows `docs/research/RESEARCH_PLAN.md` section 2. Its ADR is
`docs/adr/ADR-013-ws0-eval-runner-design.md`.

## Goal
The analyzer pipeline (`build_analysis_workflow()`) has never been run end to end against a
live Postgres (`docs/research/AUDIT.md` blocker 1) - only unit-tested in isolation. No later
research workstream (WS1-WS9) can honestly report a result without (a) proof the pipeline
runs, (b) a frozen baseline to compare against, and (c) a reusable, budget-aware way to turn
"did this get better" into a number with a confidence interval. WS0 delivers exactly those
three things and nothing else - no technique in the pipeline changes in this spec.

## Behavior
1. A developer runs `make eval` (or `uv run python -m tools.kb_eval.run --db <name>`) against
   one of the dev databases. The runner seeds or reuses that database, runs
   `build_analysis_workflow()` through the real engine against it, loads the matching
   ground-truth fixture, computes precision/recall/F1 with a 95% bootstrap CI per knowledge-item
   kind (`table_meaning`, `column_meaning`, `relationship`, `rule`, `trend`), and writes one JSON
   report to `tests/evals/reports/<db>-<run-label>.json`.
2. Before any step that would call `core/llm_gateway`, the runner estimates token count and
   cost from the payload sizes it is about to send and the configured model's price
   (`ModelPrice`), prints the estimate, and exits nonzero without calling the gateway if the
   estimate exceeds `EVAL_BUDGET_USD` (unset = no check, matching `llm_run_budget_usd`'s
   existing convention). A `--confirm` flag is required to proceed once a real (non-`fake`)
   provider is selected; its absence is not an error, just a stop.
3. The runner can target the `fake` LLM provider (already in `core/llm_gateway/providers/fake.py`)
   for zero-cost structural runs, or a real tier for a priced run - selected by
   `--llm-provider fake|real` (default `fake`).
4. Once a live run against the `small` Datapilot Store and Pagila completes without error on the
   real engine (not mocked `ctx.db`/`ctx.llm`), the state is tagged `baseline-v0` and its report
   becomes `tests/evals/reports/baseline-v0-*.json`.

## Requirements
1. The system must run `build_analysis_workflow()` through `core/engine` against a real,
   running Postgres connection for at least the `small` Datapilot Store and Pagila, with no
   mocked `ctx.db` or `ctx.llm`, and complete without unhandled exceptions.
2. Every defect that run surfaces in `core/analyzer`, `core/engine`, or `core/db_gateway` must
   be fixed (or, if out of WS0's scope, filed as a tracked follow-up referenced by id) before the
   state is tagged.
3. The system must provide `tools/kb_eval/run.py`, a CLI that accepts a database name from a
   registry (`tools/kb_eval/databases.py`: dev = `datapilot_store_small`, `pagila`; test =
   `chinook`, `airlines`; `tpch` and any BIRD/Spider subset are listed but marked
   `not_available` until a follow-up workstream converts them), an optional ground-truth path,
   `--llm-provider`, and `--confirm`, and writes a JSON report to `tests/evals/reports/`.
4. The system must provide `tools/kb_eval/metrics.py`: precision, recall, F1 per knowledge-item
   kind, each with a 95% bootstrap confidence interval (resampling the comparison unit - table,
   column, relationship, or rule - with replacement, 2000 resamples, reported alongside the
   point estimate). This module must have no dependency on Postgres or the LLM gateway so it can
   be unit-tested directly against fixed arrays.
5. The system must add `eval_budget_usd: float | None = None` to `core/common/settings.py`
   (env var `EVAL_BUDGET_USD`), documented in `.env.example`, distinct from the existing
   `llm_run_budget_usd` (that one guards one engine run; this one guards one eval invocation,
   which may launch several runs).
6. Before any call into `core/llm_gateway`, the runner must estimate the token count (from the
   payload it is about to send, using `core/llm_gateway/budget.py::estimate_tokens` or an
   equivalent static count) and the cost (from the active `ModelPrice` row), print it, and stop
   before the call if `eval_budget_usd` is set and the estimate exceeds it.
7. Every LLM call the runner makes must go through `core/llm_gateway` (no direct provider SDK
   use) and must be cacheable by (prompt version, input hash, model) so repeat runs are free -
   this reuses the gateway's existing cache, not a new one.
8. Every database read the runner makes must go through `core/db_gateway` / `core/connectors`,
   matching the rest of the codebase - no direct `psycopg` connections from `tools/kb_eval`
   except inside the test-only `testcontainers` fixtures already used by
   `tests/evals/test_rule_mining.py`.
9. The system must add a `make eval` target that runs the kb_eval runner against every dev
   database with the `fake` provider by default, so "one command reproduces baseline numbers"
   (per the plan's "done when") without spending budget unless the developer opts into a real
   provider.
10. `git tag baseline-v0` must exist, pointing at the commit where requirement 1 first passes.

## Contracts
- **API:** none. `tools/kb_eval` is a developer CLI, not a product endpoint.
- **Data:** no new platform tables. Reads existing `knowledge_items` written by the real
  `kb_persist` node during the live run; ground-truth fixtures are files under
  `tests/evals/fixtures/` (Datapilot Store's existing `ground_truth.json`, plus a new, smaller
  hand-labeled `pagila_ground_truth.json` for its declared FKs and a handful of owner-labeled
  rules/meanings, per the plan's "human labels" rule).
- **Interfaces:** `tools/kb_eval/metrics.py` exposes `precision_recall_f1(predicted, actual) ->
  MetricResult` and `bootstrap_ci(values, statistic, n_resamples=2000, alpha=0.05) ->
  ConfidenceInterval`, both Pydantic models, both pure functions (no I/O).

## Acceptance criteria
1. Given the `small` Datapilot Store seeded in a running Postgres, when
   `uv run python -m tools.kb_eval.run --db datapilot_store_small --llm-provider fake` is run,
   then it completes with exit code 0, writes a JSON report with all five knowledge-item kinds
   present, and the report's relationship precision/recall matches the already-gated numbers in
   `tests/evals/test_rule_mining.py` within rounding.
2. Given the same command with `--llm-provider real` and no `--confirm`, when the estimated cost
   is computed, then the runner prints the estimate and exits nonzero without calling the
   gateway.
3. Given `EVAL_BUDGET_USD=0.01` and a payload whose estimated cost exceeds it, when the runner
   is invoked with `--llm-provider real --confirm`, then it still exits nonzero before any
   gateway call (the budget check is enforced, not just advisory, when the variable is set).
4. Given a fixed array of 20 predicted vs. 20 actual relationship labels with a known precision
   of 0.8, when `metrics.precision_recall_f1` and `metrics.bootstrap_ci` are called, then the
   point estimate is 0.8 and the 95% interval contains 0.8.
5. Given `make eval` is run against a freshly migrated, seeded local stack, when it completes,
   then `tests/evals/reports/` contains one JSON file per dev database and the process exit code
   is 0.
6. Given the live run in requirement 1 of the Requirements section, when it is executed once
   against Pagila and once against the Datapilot Store, then both complete without unhandled
   exceptions, satisfying AC1 of the plan's "done when" for WS0.

## Out of scope
- Any change to relationship inference, meanings, rule mining, trends, or the LLM gateway's
  behavior (that is WS1-WS6). WS0 only adds measurement and fixes outright breakage found while
  proving the pipeline runs.
- TPC-H and BIRD/Spider conversion to Postgres - listed as `not_available` in the database
  registry; a follow-up decides whether the conversion cost is worth it.
- A UI or API surface for eval results - CLI and JSON files only.
- Tuning any threshold based on a test-database result - test databases are touched once per
  reported variant, never in WS0 since WS0 makes no technique change to compare.

## Test plan
- Unit: `tools/kb_eval/metrics.py` against hand-computed precision/recall/F1 and bootstrap CI
  fixtures (deterministic with a fixed RNG seed) - no Postgres, no LLM, runs in `make test-unit`.
- Unit: budget-guard logic (`tools/kb_eval/budget_guard.py` or inline) against a stubbed
  `ModelPrice`, asserting the stop-before-call behavior for AC2/AC3.
- Integration/eval (needs Docker): the live end-to-end run itself, using the existing
  `testcontainers` pattern from `tests/evals/test_rule_mining.py`, extended to drive the full
  `build_analysis_workflow()` through `core/engine` rather than calling analyzer functions
  directly.
- Manual, once, by the owner: `make eval` against the locally running stack (per the agreed
  run mode: local `apps/api`/`apps/worker` processes against the existing Postgres/Redis
  containers), to produce the actual `baseline-v0` tag and reports.

## Docs to update
- `docs/research/RESEARCH_PLAN.md` section 7 (traceability matrix): mark WS0 row's status once
  implemented.
- `docs/testing/` (whichever doc lists sample databases): add the dev/test database registry
  note.
- `docs/runbooks/` : one entry for running `make eval` and reading its budget-guard output.
- `docs/adr/ADR-013-ws0-eval-runner-design.md`: the decision record this spec implements.

## Open questions
- None blocking approval. Two things are deliberately deferred rather than left ambiguous:
  TPC-H/BIRD conversion (out of scope above) and which exact owner-labeled sample size backs
  `pagila_ground_truth.json` beyond "declared FKs + a small hand-labeled set" (to be pinned down
  while writing that fixture, not before).
