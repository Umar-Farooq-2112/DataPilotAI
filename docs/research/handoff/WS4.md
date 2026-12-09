---
status: draft
owner: research
last_reviewed: 2026-12-09
purpose: WS4 handoff - PARTIAL baseline (Parts A and B, plus Part C items 1 and 2).
---
# WS4 handoff: rule mining and ranking - partial baseline

**Status up front:** this is a **PARTIAL** baseline, matching the scope decision recorded in
`docs/research/primers/WS4-rules.md`'s "Scope note" (owner-delegated, 2026-12-08). It covers:
- **Part A:** `status_transition` shape (b) (single status column + `LAG`-derived transitions) -
  built, unit-tested, and wired into both the real analyzer pipeline and the eval harness.
- **Part B:** a deterministic ranking-signal comparison (support, succinctness, coverage,
  violation rate) over rules mined from the Datapilot Store.
- **Part C, item 1:** the 100-rule sample, done as **LLM-as-judge labeling only** (section 8),
  per a later owner decision (2026-12-08) to have Claude do it instead of doing it personally -
  explicitly, permanently **NOT** human-labeled ground truth. See section 8 for the condition
  this comes with.
- **Part C, item 2 (2026-12-09):** the write-guard injected-bad-write recall check. A later
  session established (see section 9) that real confirmed-rule write-time enforcement already
  exists in this codebase (`core/policy/rule_checks.py`, wired through
  `core/engine/dbcontext.py`'s `propose_write`/`apply_write`) - the primer's and this doc's
  earlier text below (sections 5-7) assumed no such integration existed, which was incorrect.
  This item is now measured against the real engine write path, done. This closes Part C
  entirely.

There is no ADR for WS4 yet - that would need Part C's human-preference data (which signal a
reviewer actually prefers) to make an evidence-based "which ranking signal to use" decision;
Part B's result is a different, narrower, code-only question (see below).

## 1. What changed
- `core/analyzer/rules/miners.py`: added `StatusTransitionLagCandidate`,
  `detect_status_transition_lag_candidates`, `build_status_transition_lag_query`,
  `evaluate_status_transition_lag` - shape (b), mirroring shape (a)'s existing
  detect/build/evaluate structure exactly (same table-name hints, same
  `max(5, total * 0.001)` allowed-transition threshold, same `RuleEvidence`/`MinedRule`
  construction), but reading `TableProfile.candidate_status_columns`/`candidate_timestamp_column`
  for a single status column instead of a `from`/`to` pair, and deriving transition pairs with
  `LAG(status) OVER (PARTITION BY entity_column ORDER BY time_column)` over a table that itself
  logs one status value per row (a `raw_query` escape hatch, same as the existing cross-table
  `column_comparison` query, since a window function over a subquery doesn't fit `select_from`'s
  shape). A table that already satisfies shape (a) (both a `from` and `to` column) is skipped, so
  the two shapes never double-count the same table.
- `core/analyzer/nodes.py`'s `KbRulesBlock.run`: wired shape (b) into the real production
  pipeline right after shape (a), same pattern (detect candidates, build the query through
  `ctx.db`/`BoundedQueryBuilder`, evaluate, append to `all_rules`).
- `tests/unit/analyzer/rules/test_miners.py`: 8 new unit tests covering candidate detection
  (finds a log-style table, skips a shape-(a) table, skips a non-log-named table), the built
  `LAG` query's shape, and rule evaluation (allowed-set construction, soft/hard, minimum support).
  Also confirmed by hand that the produced `params` validate against `StatusTransitionParams`/
  `HistorySource` (which already supports a bare `status_column` - no model change needed).
- `tests/evals/test_rule_mining.py`: wired shape (b) into the existing real-Postgres eval
  (`_run_analyzer`), added `status_transition_shape_b_rules_found` to the written report, and
  added a new test (`test_rule_ranking_signal_comparison`, Part B) plus its helper
  (`_ranked_items`) that computes each mined rule's support/succinctness/coverage/violation-rate
  and scores them with the new `tools/kb_eval/rule_ranking.py`.
- `tools/kb_eval/rule_ranking.py` (new): pure functions only - `RankedItem` (one rule's signal
  values plus a ground-truth-match label), `rank_by_signal`/`compare_ranking_signals` (sorts by one
  signal, reports precision@k for k in 5/10/20/40 and the rank of the first ground-truth match).
  Unit-tested in `tests/unit/tools/test_kb_eval_rule_ranking.py` (4 tests, synthetic data only).

## 2. Why (papers)
No new papers this session - the primer's 9 verified notes (FASTDC, DCFINDER, Livshits 2020,
Rapidash, TANE, HyFD, Deequ, Auto-Validate, SPADE) already cover both parts: FASTDC's own
contribution (support + succinctness scoring) is exactly what Part B measures the practical value
of; Pena/Livshits's "approximate is the normal case, not a near-miss" framing is why shape (b)'s
evaluation reuses the same `max(5, total * 0.001)` allowed-transition threshold as shape (a)
rather than requiring zero noise.

## 3. Results

### Part A: status_transition shape (b)
**No real example exists in the Datapilot Store or the dev/test databases currently available to
this session.** Checked directly: the Store's generator (`tools/datapilot_store/generate.py`)
gives every status-bearing table (`orders.status`) a dedicated `order_status_history` table with
explicit `from_status`/`to_status` columns - shape (a)'s case, not shape (b)'s. The fixture ground
truth for Pagila, Chinook and the airlines demo (`tests/evals/fixtures/*.json`) contains no
status-related rule entries at all. With shape (b) wired into the real eval harness and run
against the Store (`uv run pytest tests/evals/test_rule_mining.py`, real Postgres via
testcontainers, 2026-12-08), the written report confirms this directly:
`"status_transition_shape_b_rules_found": 0` in `tests/evals/reports/rule_mining.json`, with
`"mined_rule_count": 65` unchanged from the pre-shape-(b) baseline - i.e. it correctly finds
nothing on this data, not nothing because it silently didn't run.

The only evidence of correctness is therefore **unit-test level**: 8 passing unit tests
(`uv run pytest tests/unit/analyzer/rules/test_miners.py -q`, 2026-12-08, 30 passed) covering
candidate detection (including the shape-(a)-exclusion and name-hint cases), the built `LAG`
query's SQL shape, and rule evaluation against fabricated `ResultSet`s - plus the by-hand check
that the produced params validate against the existing `StatusTransitionParams` Pydantic model.
This is real evidence that the code is correct on the shapes it's designed for; it is **not**
evidence that the shape is common in real databases, which would need a real example to observe.

### Part B: ranking-signal comparison
Real numbers from `uv run pytest tests/evals/test_rule_mining.py::test_rule_ranking_signal_comparison`
(real Postgres via testcontainers, Datapilot Store medium scale, seed 1, 2026-12-08), written to
`tests/evals/reports/rule_ranking_signals.json`: 65 mined rules total, 5 match a ground-truth rule.

| Signal | precision@5 | precision@10 | precision@20 | precision@40 | rank of first GT match |
| --- | --- | --- | --- | --- | --- |
| support | 0.40 | 0.20 | 0.10 | 0.10 | 1 |
| succinctness (1/len(columns)) | 0.20 | 0.10 | 0.15 | 0.075 | 1 |
| coverage (support / table row count) | 0.20 | 0.10 | 0.15 | 0.075 | 3 |
| inverse violation rate (1 - violation_rate) | 0.20 | 0.10 | 0.15 | 0.075 | 1 |

On this one run, `support` alone gives the best ordering of these four signals (highest
precision@5/@10, ties for first place on rank-of-first-match). This is a **single data point on
one database at one scale** - not a general claim, and explicitly not validated against what a
human reviewer would actually want to see first (that's Part C's 100-rule sample, not run). It
also should not be over-read: 65 mined rules against only 8 ground-truth rule ids is a small,
Store-specific sample, and several of the non-support signals are tied with each other because the
Store's generated rules mostly share similar column counts and clean (zero-violation) evidence,
so this particular dataset doesn't strongly separate succinctness/coverage/violation-rate from one
another.

**Pre-existing, unrelated observation:** `test_rule_mining_precision_recall` (the existing gate 1
recall check, not part of WS4's own scope) currently fails in this environment - missing
ground-truth rules 1 (`allowed_values`), 2 (shape-(a) `status_transition`) and 7
(`column_comparison`) - both before and after every WS4 change in this session (confirmed by
stashing all WS4 changes and re-running mypy/the same gate; the failure is identical either way).
This is not a regression introduced here and fixing it is out of WS4 Part A/B's scope; flagging it
because it's visible in the same report file this handoff cites numbers from.

## 4. "Explain it in 2 minutes"
We built the second, less common way the system can learn "an order goes from pending to paid to
shipped" style rules: instead of reading them off a dedicated history table that already records
both the old and new status side by side (already built), it now also knows how to work them out
from a plainer log that only records "this entity's status became X at time T" by comparing each
row to the entity's own previous row. Our own test database doesn't happen to contain a table
shaped that way, so we can't yet show it catching a real example - but we proved with fabricated
data that the logic itself is correct, and wired it into both the live product pipeline and the
measurement harness so the day a real database like that shows up, it gets used and counted
automatically. Separately, we measured which simple number (how much data supports a rule, how few
columns it touches, how much of the table it covers, how clean it is) best predicts "this is a
real rule, not a coincidence" - on our one test database, "how much data supports it" won, but
that's one data point, not a general verdict, and we deliberately did not ask a human to confirm
it, since that's a bigger step we're leaving for the owner.

## 5. Five likely reviewer questions, with model answers
1. **"Why build shape (b) if nothing in the available data exercises it?"** The primer's own
   owner-delegated decision was to build it regardless ("a bounded, well-specified, plausibly
   common real shape... cheap to implement and unit-test regardless of whether the current
   dev/test databases happen to contain an example") - the absence of a live example here doesn't
   make the shape wrong or unlikely to matter on a real customer database; it only means we
   can't yet report a measured recall number for it.
2. **"Is the Part B ranking result generalizable?"** No - stated directly in section 3: one
   database, one scale, one seed, 5 positives out of 65 mined rules. It answers "on this data, did
   sorting by X put the known-good rules near the top," not "which signal should we ship."
3. **"Why no ADR for WS4?"** An ADR needs a decision with evidence behind it; the real decision
   here ("which ranking signal to surface to a reviewer, or whether the LLM should filter
   instead") needs Part C's human-labeled sample, which is explicitly not run. Writing an ADR now
   would be deciding ahead of the evidence CLAUDE.md requires.
4. **"Could the LLM-as-meaningfulness-filter question (also in the primer) have been answered
   here instead?"** No - it's explicitly out of scope for this change (the task's own "Hard
   constraints" exclude the explain-only LLM-call path in `core/analyzer/rules/`, and zero LLM
   cost was required for this baseline).
5. **"What would make shape (b) worth keeping active in production (`core/analyzer/nodes.py`) if
   it never fires on any known test database?"** It's cheap to run (one extra query per candidate
   table, same cost profile as shape (a)) and the detection is conservative (name hint + status
   column + timestamp + entity FK, same bar as shape (a)), so the downside of leaving it wired in
   is low; the alternative (write the code but never call it from the real pipeline) would leave
   real customer databases that do have this shape undiscovered for no real savings.

## 6. Three quiz questions for the owner
1. Why is a "0 rules found, but wired in and 8 unit tests pass" result a real, honestly-reported
   baseline for shape (b), rather than either "nothing was done" or "it works, ship it"?
2. Why does Part B's support-wins-on-this-run result not answer the same question as Part C's
   100-rule human-labeled sample, even though both are about "which signal is best"?
3. If a future real customer database turns out to have a shape-(b)-eligible table, what's the
   first number you'd want to see from it before trusting the rule it produces?

## 7. "I can't yet explain" checklist
- [x] **Part C, item 1 (100-rule sample):** done as LLM-as-judge labeling only (section 8), per
      the owner's explicit 2026-12-08 delegation decision - **NOT** the human-labeled sample
      CLAUDE.md originally asks for. The owner's own labeling pass, if ever done, would still be
      new evidence, not something this session's labels can stand in for.
- [x] **Part C, item 2 (write-guard injected-bad-write recall):** done (section 9, 2026-12-09).
      The real write-guard integration already existed (`core/policy/rule_checks.py` via
      `core/engine/dbcontext.py`) - this item's earlier text above assumed otherwise, which was
      wrong; measured against it directly, no invented outcome.
- [ ] Whether shape (b)'s conservative candidate-detection bar (table name must contain
      `history`/`log`/`audit`) is too narrow for real customer schemas that use other naming
      conventions for the same pattern (e.g. `*_events`, `*_timeline`) - not tested, since there is
      no real example to check it against yet.
- [ ] Whether Part B's one-database result would hold up on Pagila or another dev database with a
      different rule mix - not run this session (kept to the Store, the database the existing
      `test_rule_mining.py` machinery already runs against, per the task's own framing of this as
      an extension of that harness, not a new multi-database eval).

## 8. Part C, item 1: the 100-rule sample - LLM-as-judge, NOT human-validated

**Status up front, repeated because it matters:** this section covers **LLM-as-judge labels**,
not the owner's own human labels. The primer's scope note and CLAUDE.md both say the 100-rule
sample needs the owner's own judgment because an LLM-as-judge score has to be *validated against*
real human judgment, not substitute for it (Shankar et al., already verified for WS3, re-read for
WS4's own "LLM as meaningfulness filter" question). The owner explicitly decided (2026-12-08) to
have Claude do this labeling anyway, on the explicit, standing condition that it is never written
up anywhere in this repo as "human-labeled," "ground truth," or "the owner's labels." This section,
`docs/research/results/ws4-llm-judge-labels.json` (the dataset's own top-level `status` field) and
`tests/evals/reports/ws4-llm-judge-ranking.json` all say so directly for exactly this reason. The
write-guard injected-bad-write recall check (Part C, item 2) is **not** covered here and remains
open - see the unchanged checklist item below.

**What was sampled.** `tools/kb_eval/ws4_llm_judge.py` reads real `knowledge_items` rows of
kind `rule` already persisted by the actual production pipeline (not re-mined, not invented) for
every non-failed connection in the local platform database: `pagila-demo2`, `chinook-demo`,
`ecommerce-db`, `ecommerce-db-2`, and `datapilot-store-rowlevel-test` - 377 real mined rules total.
A seeded (`20261208`) random shuffle draws 100 of them, across whatever rule-type mix they
actually have (67 `not_null`, 16 `column_comparison`, 14 `unique`, 3 `range` - no `allowed_values`
or `status_transition` rules happened to be mined on these particular connections, so none appear
in the sample; this is not an enforced quota, just what a true random draw happened to contain).

**Who labeled, and why no separate gateway call was made.** The task's own instruction was to use
`core/llm_gateway` "if you make model calls to do the labeling" - i.e. only if a *separate* model
call is used for it. Claude (the assistant doing this task) is itself the LLM carrying out the
judging, so `classify()` in `tools/kb_eval/ws4_llm_judge.py` encodes that judgment directly and
reproducibly (table/columns/params/support/violation_rate/confidence only - the same evidence a
human reviewer would see, nothing more) rather than issuing a second, unreproducible model call
through the gateway to do the same thing. Real LLM-gateway spend for this dataset is **$0.00** -
no gateway call of any kind was made.

**Label distribution:** 74 `meaningful`, 13 `not_meaningful`, 13 `unsure` (full detail and
one-sentence reasons for all 100: `docs/research/results/ws4-llm-judge-labels.json`). The
criteria that drove the 26 non-`meaningful` labels, in short:
- **Mined on a Pagila SQL view, not a base table** (`film_list`, `nicer_but_slower_film_list`,
  `customer_list`, `actor_info` - 9 of the 100): labeled `unsure`, since a rule here reflects the
  view's own query shape (often a straight pass-through of an already-covered base-table column),
  not an independently enforceable constraint.
- **Coincidental timestamp uniqueness** (`unique` on `payment_date` within one monthly
  `payment_p2022_XX` partition - 3 of the 100): labeled `not_meaningful` - a fine-grained
  timestamp column is expected to look unique by clock-granularity chance among a few thousand
  rows, which is exactly the "approximate-uniqueness-under-sampling" failure mode WS1's ADR-015
  and this primer's own "misconceptions" section both already flag.
- **Partition-boundary artifacts** (`column_comparison` of `payment_date` across two different
  monthly partitions of the same table, e.g. `_01 <= _07` - 6 of the 100): labeled
  `not_meaningful` - true by the partitioning scheme's own date ranges, not a discovered rule.
- **Trivial by scale mismatch** (`employees.birth_date`/`hire_date` vs. an `orders` date column,
  on a 9-row `employees` table - 3 of the 100): labeled `not_meaningful` - any employee's
  decades-old birth/hire date is trivially before any recent order date.
- **Unrelated audit timestamps** (`film_category.last_update` vs. `inventory.last_update` - 1 of
  the 100): labeled `not_meaningful` - two independent entities' own audit columns that happen to
  have been seeded together, no real business link.
- The remaining 4 `column_comparison` rules without a clear business relationship from the fields
  alone were labeled `unsure` rather than guessed either way.
- Genuinely meaningful rules (74 of 100) include real not-null/FK invariants on base tables,
  primary/business-key uniqueness, positive-domain `range` rules, and real pricing/lifecycle
  `column_comparison` invariants (`order_details.unit_price <= products.unit_price`,
  `refunds.amount <= payments.amount`, `orders.order_date <= orders.required_date`, etc.).

**Ranking-signal comparison against these labels** (`tests/evals/reports/ws4-llm-judge-ranking.json`,
same `rank_by_signal`/`compare_ranking_signals` code as Part B, target relabeled from
"matches ground truth" to "labeled `meaningful`" for this run only):

| Signal | precision@5 | precision@10 | precision@20 | precision@40 | rank of first match |
| --- | --- | --- | --- | --- | --- |
| support | 0.80 | 0.70 | 0.75 | 0.75 | 1 |
| succinctness | 0.80 | 0.70 | 0.80 | 0.775 | 1 |
| coverage | 0.00 | 0.00 | 0.50 | 0.75 | 11 |
| inverse violation rate | 0.60 | 0.70 | 0.80 | 0.775 | 1 |

`support` and `succinctness` tie for best at k=5 (0.80); `coverage` is clearly worst, driven by a
real artifact visible in the raw data: several `column_comparison` rules have `support` (a
cross-table pair count) larger than the single table's own row count used as the coverage
denominator, pushing their `coverage` score above 1.0 and scrambling the ordering. This is a
**single run on 100 LLM-judge-labeled items from five specific connections, at one seed** - not a
cross-validated or human-confirmed general claim, same caveat as Part B's own result, and
explicitly not comparable to Part B's ground-truth-match numbers (different target label,
different and much larger rule population).

**One honest limitation:** `classify()`'s criteria were written by Claude for this task and are
themselves unvalidated - the entire reason Part C, item 1 was flagged non-delegable in the first
place is that an LLM's own notion of "business-meaningful" can diverge from a real human
reviewer's, and nothing in this session checks that. This dataset answers "what does an LLM judge
applying a stated, inspectable rubric say about these 100 real rules," not "what would the owner
say" - the owner can still do the original, un-substituted 100-rule pass later and compare.

## 9. Part C, item 2: the write-guard injected-bad-write recall check (2026-12-09)

**Correction to sections 5-7 above.** Those sections, written on 2026-12-08, said this item
"needs a real write-guard integration design that doesn't exist in this codebase yet." That was
wrong. A survey done at the start of this session found the real integration already in place:
confirmed-rule write-time enforcement lives in `core/policy/rule_checks.py` (checkers for
`allowed_values`, `range`, `not_null`, `unique`, `status_transition`, `column_comparison`), wired
through `core/engine/dbcontext.py`'s `_confirmed_rules()`/`propose_write()`/`apply_write()`, which
binds a `rule_checker` into `core/connectors/postgres/connector.py`'s `preview_write()`/
`apply_write()`. A hard-rule violation raises `WriteRuleViolation` there, caught by the engine as
`PolicyBlocked`; a soft-rule violation requires approval instead of a hard block. This section
measures how well that real, already-correct design actually works, using real injected bad
writes - not a design proposal, not a new enforcement mechanism.

**What was built and run.** A real customer-side Postgres table (`orders`: `order_id`, `status`,
`price`, `max_price`) was profiled and mined by the production miners (the exact
`_mine_single_column_rules` helper `core/analyzer/nodes.py`'s `KbRulesBlock` calls in
production), persisted through the real `core/analyzer/persist.py:persist_knowledge_map`
(`suggested`), then confirmed by setting `status`/`decided_by`/`decided_at` on the real
`knowledge_items` row exactly as `apps/api/routes/knowledge_map.py`'s PATCH endpoint does - the
only mechanism this codebase has for a rule to become `confirmed`. Two confirmed hard rules
(`not_null` on `status`, `range` on `price`, both genuinely mined with zero violations on 300 real
seed rows) and one confirmed soft rule (`column_comparison`, `price <= max_price`, genuinely mined
with 1 real violation out of 300 rows, hence `soft=True`) were used. 15 injected bad writes (5 per
rule) and 15 control (clearly-valid) writes were run through the real `EngineDbContext.
propose_write()`/`apply_write()` path against a real Postgres (testcontainers), same harness
pattern as `tests/evals/test_rule_mining.py`. Full detail and per-trial results:
`tests/evals/reports/ws4-write-guard-recall.json` (`uv run pytest
tests/evals/test_write_guard_recall.py`, 2026-12-09).

**One substitution, honestly flagged.** The primer's own example pairing for the two hard rules
was `allowed_values` + `range`. Checked by hand against this table: `candidates_allowed_values`'s
split-half stability check (`evaluate_allowed_values`, via `build_allowed_values_split_query`)
splits by a hash of the column's *value*, not a row id, so every row of a given value lands
entirely in one half or the other - the two halves can never see the same value, so
`evaluate_allowed_values`'s "both halves see the same values" check (see its own unit test,
`test_evaluate_allowed_values_requires_split_half_stability`) can only pass when no value reaches
even a 1% share of its own half, which is essentially never true for a real, low-cardinality enum
column. This is a real, pre-existing miner gap - consistent with this same handoff's own Part A/B
observation (section 3) that ground-truth rule 1 (`allowed_values`) is already never found by
`test_rule_mining_precision_recall` on the Store, before and after every WS4 change. Fixing that
miner is a different workstream's scope, not this item's; `not_null` was substituted as the second
hard rule so this eval still measures two genuinely, independently real confirmed hard rules plus
a real soft rule, instead of inventing a workaround for the other bug.

**Results - real recall and real false-positive rate, nothing extrapolated.**

| | attempted | caught / not wrongly blocked | rate |
|---|---|---|---|
| Bad writes (recall) | 15 (10 hard: `not_null`, `range`; 5 soft: `column_comparison`) | 15 | **1.0** |
| Good writes (false-positive rate) | 15 | 0 wrongly blocked | **0.0** |

All 10 hard-rule-violating writes (status set to `NULL`; price set negative) were blocked at
`propose_write` (`decision.result == "block"`) **and** at `apply_write` (raised `PolicyBlocked`,
wrapping the connector's `WriteRuleViolation`) - the double-check both layers are supposed to
provide both fired. All 5 soft-rule-violating writes (price pushed over its row's own `max_price`)
were correctly flagged `decision.result == "approve"` rather than hard-blocked, matching the
design (a soft violation needs a human, not a wall). All 15 control writes (valid status changes,
valid price changes, valid `max_price` increases) came back `"allow"` at `propose_write` and
applied successfully at `apply_write` with no exception - the guard never second-guessed a write
that didn't touch any confirmed rule's boundary.

**Stated plainly, since recall happening to be 1.0 is not the same as "nothing more to check."**
This is deterministic application code being exercised by a fixed, hand-designed set of 30
trials on one small synthetic table at one point in time - a clean result here means these 30
specific trials against this specific confirmed-rule set behaved correctly, not that write-time
rule enforcement is bug-free for every rule type, every SQL shape, or every real customer
database. In particular: `unique` and `status_transition` checkers in `rule_checks.py` were not
exercised by this eval at all (no confirmed rule of either type was available to test against,
for the same reason `allowed_values` wasn't - see the substitution note above); `INSERT`
statements were not tried, only `UPDATE`; and every write here affected exactly one row, so
multi-row write behavior (e.g. a batch `UPDATE` where only some affected rows violate a rule) is
unmeasured. These are real, named gaps for a future pass, not hidden.

**Defense-in-depth fix, separate from the measurement itself.** While reading every real caller of
`PostgresConnector.preview_write`/`apply_write` (`grep -rn "apply_write\|preview_write" core/
apps/ tests/`) to decide where the `rule_checker` closure actually gets bound, one real gap was
found: both methods' `rule_checker` parameter defaulted to `None`, so any direct caller that
forgot to pass one would silently skip confirmed-rule checking entirely - fail OPEN, the opposite
of CLAUDE.md's "fail closed" hard rule. Every real production caller (`core/engine/dbcontext.py`)
already always passes a real `rule_checker`, so this was latent, not currently exploited - but
latent is still a real gap under "fail closed," not a hypothetical one. The only real callers that
omit it are `tests/integration/test_postgres_connector.py`'s own connector-mechanics tests
(testing `preview_write`/`apply_write`'s transaction/conflict/exactly-once behavior in isolation,
deliberately not exercising rules at all) - a legitimate, narrow case for "no rule check," not a
production path. Fix: the default is removed from both `core/connectors/base.py`'s `Connector`
protocol and `core/connectors/postgres/connector.py`'s implementations (kept required, typed
`RuleChecker | None`, not given a sentinel) - every caller must now write `rule_checker=None` out
loud if it really means "skip checking," so it can never happen by omission. The three
connector-mechanics tests were updated to pass `rule_checker=None` explicitly; a new regression
test (`tests/unit/connectors/test_apply_write_rule_checker_required.py`) asserts the parameter has
no default on the live signatures and that a caller which omits it entirely now gets a `TypeError`
at call time. `uv run pytest tests/unit -q` (1,270 passed, 1 skipped, 3 failed - the 3 failures
are pre-existing and unrelated to this change, confirmed by reproducing them identically on a
clean `git stash` of this session's changes) confirms nothing else broke.

## Status
PARTIAL baseline. Part A (shape (b)) is implemented, unit-tested, wired into both the real
pipeline and the eval harness, and measured as "0 real-database examples seen, correct on
fabricated data." Part B (ranking-signal comparison against ground truth) produced one real,
database-specific result (support best-orders ground-truth matches on the Store at this scale)
with its limits stated plainly. **Part C, item 1 (the 100-rule sample) is done as LLM-as-judge
labeling (section 8 above) - explicitly NOT the human-labeled sample CLAUDE.md asks for**, per the
owner's own delegation decision and its stated condition. **Part C, item 2 (the write-guard
injected-bad-write recall check) is now done (section 9, 2026-12-09)**: the real write-guard
integration already existed in this codebase (`core/policy/rule_checks.py`, wired through
`core/engine/dbcontext.py`); measured against it directly - 15/15 injected bad writes caught
(recall 1.0), 0/15 valid control writes wrongly blocked (false-positive rate 0.0) - plus a small,
separate defense-in-depth fix (`PostgresConnector.preview_write`/`apply_write`'s `rule_checker`
default removed). **This closes WS4 Part C entirely.** No ADR yet (the ranking-signal/LLM-as-
filter general questions are still open); the traceability matrix reflects both Part C items 1
and 2 as done.
