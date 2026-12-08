---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: WS9 handoff - the end-to-end synthesis ("does the better map give better tools?") over
  WS2/WS3/WS4/WS7's already-completed real results. No new LLM spend in this workstream.
---
# WS9 handoff: does the better map give better tools? (end-to-end synthesis)

**Status up front:** WS9 does not re-run any eval. Per `docs/research/RESEARCH_PLAN.md` section 4,
WS9's job is to wire up the one reproduction command and write the one cost table / one results
table that ties WS2 (relationships), WS3 (meanings), WS4 (rules) and WS7 (tool generation) together
into the central claim. Every number below is copied, not re-derived, from the four workstreams'
own handoff notes (`docs/research/handoff/WS2.md`, `WS3.md`, `WS4.md`, `WS7.md`); the only new
arithmetic is a plain sum of already-reported dollar figures, not a new measurement.

## 1. What changed

- `Makefile`: added `eval-ws7` (also the WS9 reproduction target), which runs
  `tools/kb_eval/ws7_tool_ablation.py` - the real, already-committed WS7 ablation harness, not a
  new pipeline - against a connection-id/tenant-id pair (default: the already-analyzed Datapilot
  Store connection WS7 itself used, overridable via `CONNECTION_ID`/`TENANT_ID` make variables).
  Default `LLM_PROVIDER=fake` costs $0; `make eval-ws7 LLM_PROVIDER=real CONFIRM=1` reproduces the
  real-$ run (not re-run here - see section 3's cost table and "verification" below).
- `Makefile`'s `eval` target comment updated to point at `eval-ws7` instead of saying WS7's
  ablation "isn't wired in" with no pointer - `eval` itself is unchanged (still the WS0 fake-
  provider dev-split runs only), so nothing it already did is broken.
- `Makefile`'s `help` target regex (`^[a-zA-Z_-]+:.*## `) was missing `0-9`, so a target name
  containing a digit (`eval-ws7`) silently did not appear in `make help` - fixed
  (`^[a-zA-Z0-9_-]+:.*## `), a one-line, side-effect-free widening verified against every existing
  target (all re-appear correctly, `eval-ws7` now also appears).
- This file (`docs/research/handoff/WS9.md`), new.
- `docs/research/RESEARCH_PLAN.md` section 7: added a "Tool generation" row for... (see this note
  under "Integration" below) - a new "Integration (WS9)" traceability row.

**Verification performed:** `make eval-ws7` was run once with the default fake provider against the
real, already-analyzed Store connection (`conn_01M95ZJPWQBX2FTHKJJ1FH45A5`,
`ten_01M8SJ83CF8FBXCJ7DY6TAVY9P`) and completed cleanly end to end (knowledge-map load, all 3 arms'
tool catalogs built, SQL-lint report, 18 fake-provider task executions, report written to
`tests/evals/reports/ws7-tool-ablation.json`, which is gitignored and was deleted again afterward
per "do not spend real LLM money" / no new artifact to commit). On this machine, `DATABASE_URL`'s
default hostname (`postgres`, the docker-compose service name) does not resolve from the bare host
shell, and a locally-installed PostgreSQL happened to be listening on the same `localhost:5432`
port, so the verification run was made via `docker run --network deploy_default` against the same
Postgres container the real WS7 numbers came from, with the compose stack's `secrets_data` volume
mounted so the connection's stored credentials were readable - a local networking quirk of this one
machine, not a defect in the command or the Makefile. The command and its defaults are otherwise
exactly what a normal `make eval-ws7` invocation runs.
**This verification run used the fake LLM provider (no tool is ever actually chosen by a fake
response), so it does NOT reproduce WS7's real task-success/invalid-write numbers** - it confirms
the harness, the knowledge-map load, the tool-catalog construction for all 3 arms, and the
SQL-lint path all still run correctly end to end against real data, which is what "one reproduction
command...works" requires at this stage without spending more money. The real $-costed numbers in
the results table below are WS7's own already-committed, already-reported numbers.

## 2. Why

No new literature - WS9 is a synthesis step, not a new research question. The claim it reports on
("does the knowledge map make generated tools better?") is exactly WS7's own research question
(`RESEARCH_PLAN.md` WS7 entry: "what does the knowledge map add to tool quality?"), already answered
once by WS7's 3-arm ablation; WS9's job is to say what that answer means for the whole system and
what else (WS2, WS3, WS4) feeds into "better map" in the first place.

## 3. Results

### Cost table (real $ spend, copied from each workstream's own handoff note)

| Workstream | What the spend was for | Real $ spend | Calls | Source |
|---|---|---|---|---|
| WS2 (relationships) | Deterministic inference, no LLM calls | $0.00 | 0 | `docs/research/handoff/WS2.md` (no LLM cost reported anywhere in it) |
| WS3 (meanings) - baseline | 10-table real-model run, BIRD `superhero` | $0.046 | 21 | `docs/research/handoff/WS3.md` section 3 |
| WS3 (meanings) - payload ablation (Part A) | 3 tables x 5 payload variants | $0.03693365 | 15 | `docs/research/handoff/WS3.md` section 8 |
| WS3 (meanings) - downstream text-to-SQL check (Part B) | 52 questions x 2 conditions + repair retries | $0.0774369 | 149 | `docs/research/handoff/WS3.md` section 9 |
| WS4 (rules) - LLM-judge 100-rule sample | Claude judged directly; no separate gateway call made | $0.00 | 0 | `docs/research/handoff/WS4.md` section 8 |
| WS7 (tool generation) - full ablation build/debug | Every real-provider call made while building/debugging the harness | $0.0305 | 72 | `docs/research/handoff/WS7.md` section 3 |
| WS7 (tool generation) - committed report only | The final, corrected 18-call run (6 tasks x 3 arms) whose numbers are reported below | $0.0054 | 18 | `docs/research/handoff/WS7.md` section 3 |
| **Sum (WS2+WS3 baseline+WS3 Part A+WS3 Part B+WS4+WS7 full-build)** | plain addition of the rows above (excluding the WS7 "committed report only" row, which is a subset of the WS7 full-build row, not additional spend) | **$0.1908706** | 257 | arithmetic only, not a new measurement |

### Results table (one headline number per workstream)

| Workstream | Headline result | Source |
|---|---|---|
| WS2 (relationships) | Pagila (dev) F1 0.85 -> 0.90 after 3 targeted fixes (precision 0.83 [0.71,0.93], recall 0.97 [0.92,1.0]). Chinook (test): precision 1.0 [1.0,1.0], recall 0.82 [0.55,1.0], F1 0.90, 0 false positives. Airlines (test): precision 1.0 [1.0,1.0], recall 0.57 [0.14,0.86], F1 0.73, 0 false positives. | `docs/research/handoff/WS2.md` section 3 |
| WS3 (meanings) | No gold-reference accuracy score exists; baseline is a correctness/robustness check (10/10 tables well-formed, correct on real unseen BIRD data). Payload ablation: token-overlap-F1 vs. BIRD's own descriptions *decreases* as payload richness increases for 2 of 3 tables (metric artifact, not necessarily a quality decrease - see WS3.md section 8). Downstream text-to-SQL: raw accuracy WITH descriptions 42.3% [28.8%,55.8%] vs. WITHOUT 53.8% [40.4%,67.3%] (opposite of ColSQL's own finding), but conditional on a query actually being produced, accuracy is statistically flat (84.6% [69.2%,96.2%] vs. 84.8% [72.7%,97.0%]) - the raw gap is dominated by a gateway structured-output failure-rate confound (50% vs. 36.5%), not by descriptions making SQL reasoning worse. | `docs/research/handoff/WS3.md` sections 3, 8, 9 |
| WS4 (rules) | `status_transition` shape (b): built, unit-tested (8 tests), 0 real-database examples found to measure recall against (not a defect - checked, not assumed). Ranking-signal comparison against 5 ground-truth matches (Store, 65 mined rules): `support` best at precision@5 0.40. LLM-judge 100-rule sample (NOT human-validated, per owner's explicit delegation and condition): 74 `meaningful`, 13 `not_meaningful`, 13 `unsure`; ranking-signal comparison against those labels: `support`/`succinctness` tie best at precision@5 0.80, `coverage` worst (0.00) due to a denominator artifact. | `docs/research/handoff/WS4.md` sections 3, 8 |
| WS7 (tool generation) | 3-arm ablation, 6 tasks, real `gpt-5-mini`: task success A (schema only) 5/6, B (+map descriptions) 5/6, C (+rule-derived constraint) 6/6. Invalid-write-let-through on the one deliberately-bad-status task: A yes, B yes, C no. SQL-lint pass rate 17/17 (100%). | `docs/research/handoff/WS7.md` section 3 |

## 4. "Explain it in 2 minutes"

We asked: does a better knowledge map (the plain-English table/column descriptions and the
confirmed business rules Datapilot mines) actually make the tools built on top of it better? WS7
already ran the direct test: give a real model the same 5 real tools three ways - bare names and
types; names and types plus real descriptions from the map; that plus one real rule turned into a
hard parameter constraint - and have it do 6 small real tasks. The honest answer, on this first,
small pass: the descriptive text alone didn't move whether the model picked the right tool (5/6 in
both cases) - but the one safety rule did exactly what it should, blocking the only invalid write
the other two arms let through. So "the map helps" is true for its rule-derived constraints, not
(yet, measurably) for its descriptive text, on this suite. That one result sits on top of three
other real results: the relationship-discovery fixes that make the map's foreign keys trustworthy
(WS2, F1 up to 0.90 on real test databases), the meanings pipeline that writes those descriptions
(WS3, correct on unseen real data, but with an unresolved downstream-accuracy confound), and the
rule miner that produces the constraints WS7's arm C used (WS4, one real ranking-signal result, not
yet a human-validated one). Total real money spent getting here: about 19 cents.

## 5. Five likely reviewer questions, with model answers

1. **"Is this the real end-to-end claim, or just WS7 again?"** It is WS7's own result, reported
   honestly as what it is: WS7 already ran almost exactly the knowledge-map -> tools ->
   task-success/invalid-write comparison WS9 calls for, on one small database with 6 tasks. WS9's
   job here was to confirm that result is genuinely reproducible with one command and to show how
   WS2/WS3/WS4's own results feed the map that WS7's arms B and C are built from - not to redo the
   measurement.
2. **"Why does the map's description text not help here, when the rule constraint clearly does?"**
   Because 4 of the 5 non-invalid tasks in WS7's suite are simple lookups/filters that a bare
   schema already fully determines - the suite was not built to stress-test ambiguous tool choice,
   so there was no room for description text to change the outcome. The rule constraint, by
   contrast, changes what is *possible* (an out-of-range enum value is rejected by the schema
   itself), which doesn't depend on task difficulty the same way.
3. **"How solid is the WS2/WS3/WS4 foundation this result sits on?"** Mixed, and that's reported
   plainly rather than smoothed over: WS2's relationship fixes are measured on 3 real databases
   with real confidence intervals (solid). WS3's own downstream check is confounded by a gateway
   reliability issue not yet root-caused (open). WS4's rule-mining recall for the new shape (b) has
   zero real-database examples to measure against, and its ranking-signal comparison is one
   database at one scale, with the human-validation step (Part C item 1) replaced by an LLM judge
   under an explicit, flagged owner delegation - not the originally-planned evidence.
4. **"Why is the cost table in cents, not dollars, for something called 'the central claim of the
   work'?"** Because the system is designed to be cheap to evaluate (caching, a fake provider for
   pipeline checks, small deliberately-scoped real runs) - cheap is a feature of the eval design,
   not a sign the claim wasn't tested seriously. Every dollar amount above is a real, gateway-logged
   spend, not an estimate.
5. **"What would make you trust this more?"** A larger WS7 task suite (ambiguous tool choice,
   multi-constraint parameters, more than one invalid-write case) with `pass^k` repeated trials: a
   root cause for WS3's structured-output failure-rate confound, so the downstream text-to-SQL
   number stops being confounded; and WS4's actual human-labeled 100-rule sample, since the
   LLM-judge substitute is explicitly not validated against human judgment.

## 6. Three quiz questions for the owner

1. WS7's arm B (descriptions) showed no task-success gain on this suite, but WS3's own downstream
   check (a different harness, a different question) also found descriptions didn't measurably help
   once the gateway confound is removed. Do you read these as two independent pieces of evidence
   pointing the same way, or as the same underlying limitation (this model/prompt combination simply
   doesn't benefit from longer schema text) showing up twice?
2. The cost table sums to about $0.19 across every real-spend workstream feeding this claim. If the
   budget were 10x larger, which single workstream's gap (WS2's surrogate-overlap question, WS3's
   gateway confound, WS4's write-guard check, or WS7's task-suite size) would you spend it closing
   first, and why?
3. Given that WS4's Part C item 1 is explicitly LLM-judged, not human-validated, how much weight
   should the "support/succinctness tie at precision@5 0.80" ranking result carry in a real product
   decision about which rules to surface first to a reviewer?

## 7. "I can't yet explain" checklist

- [ ] Whether WS7's clean A/B-vs-C separation on the one invalid-write task would hold on a larger,
      harder task suite (ambiguous tool choice, multi-constraint parameters) - not tested; WS7's own
      checklist already flags this and WS9 doesn't add new evidence on it.
- [ ] Whether WS3's structured-output failure-rate confound (50% vs. 36.5% of calls failing before
      producing a query) is root-caused - it is not; it remains an open WS6-adjacent gateway
      reliability question that sits underneath WS3's downstream-accuracy result.
- [ ] Whether WS1's sampling/distinct-count-estimation gap (ADR-015 fixed the approximate-unique
      rule's honesty, but pg_stats-as-primary-estimator and error bars remain undecided per the
      traceability matrix) would change any of WS2's or WS4's numbers on a database large enough to
      need sampling - not tested here.
- [ ] Whether WS4's Part C item 2 (write-guard injected-bad-write recall) would materially change
      the "does the map make tools safer" story if it existed - it doesn't exist yet as a connected
      feature, so this remains unmeasured, not merely unreported.

## 8. Limitations, named plainly (why this is a first-pass answer, not a final one)

- **WS7's suite is small and single-database.** 6 tasks, one small database (the Datapilot Store),
  one real model call per task per arm. `pass^k` repeated-trial reliability was explicitly skipped
  (not shortcut - an owner-delegated decision recorded in WS7's own handoff), so there is no
  evidence yet about how consistent any of these outcomes are across repeated trials.
- **WS3's payload ablation found an inconclusive, confounded downstream result.** The raw
  with-vs-without-descriptions accuracy gap (42.3% vs. 53.8%) is dominated by a gateway
  structured-output failure-rate difference, not by descriptions changing SQL reasoning quality;
  conditional accuracy is statistically flat. This means WS9 cannot yet say whether a richer map
  helps *downstream SQL generation* at all - only that WS7's small ablation found no task-success
  difference for a specific agent-tool-calling setup.
- **WS1's sampling gap is still open.** The traceability matrix lists distinct-count-estimation
  upgrades (pg_stats as primary estimator, error bars) as a separate, still-undecided question; any
  of WS2's or WS4's results on a database large enough to need sampling could be affected by this in
  ways not yet measured.
- **WS4's write-guard check (Part C item 2) was never built or run.** "Do rule-derived constraints
  prevent invalid writes" is answered only by WS7's one arm-C task (a model-facing schema
  constraint, not a server-side write-guard check against a confirmed rule) - the originally-planned
  write-guard recall check against injected bad writes does not exist as a connected feature and no
  invented result stands in for it.
- **WS4's human-validation step was replaced with an LLM judge, under an explicit owner condition
  that this substitution is never reported as human-validated anywhere** - repeated here for the
  same reason WS4.md repeats it: the ranking numbers in this synthesis's results table that depend
  on the 100-rule sample inherit that same caveat.

## Status

Implemented. `make eval-ws7` added and verified to run the real, already-committed WS7 harness
end to end (fake provider, $0) against the real, already-analyzed Store connection; the real-$
numbers in the cost/results tables above are WS7's own already-reported numbers, not re-run here
per the task's explicit "do not spend real LLM money" instruction (the existing committed numbers in
`docs/research/handoff/WS7.md` were sufficient - no report JSON was missing). The honest answer to
"does the better map give better tools?" is: its rule-derived constraints measurably did (WS7 arm C
blocked the one invalid write arms A/B let through); its descriptive text, on this small 6-task
suite, did not show a measurable task-success benefit (arm B tied arm A at 5/6). Every limitation
listed in section 8 is real and unresolved - this is a first-pass synthesis of first-pass results,
not a final verdict.
