---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS4 (rule mining and ranking) before any WS4 code changes.
---
# WS4 primer: rule mining and ranking

## Why this workstream exists
`core/analyzer/rules/miners.py` already mines six kinds of rules today (`allowed_values`, `range`,
`unique`, `not_null`, `status_transition` shape (a), `column_comparison`), each as a pure
candidate-generation step plus a pure threshold-evaluation step against real query results, fed
through a confirm/edit/reject workflow. WS4 measures how good these six miners actually are (not
whether to replace them with something else), and specifically whether the LLM is used in the
right place - today it only writes explanations for already-mined rules; the plan asks whether it
would do more good as a *filter* ("is this mined rule business-meaningful or just a coincidence in
this sample?") instead.

## The three ideas you need

**1. A mined rule is a restricted case of a much older, more general idea: integrity constraints.**
`not_null`, `unique` and `range` are specific instances of functional dependencies (FDs) and
denial constraints (DCs) - a general predicate-logic formalism that can express "this column never
decreases across rows," "these two columns together determine a third," and more (Chu, Ilyas,
Papotti 2013). TANE (1999) and HyFD (Papenbrock and Naumann 2016) are the foundational algorithms
for discovering FDs efficiently at scale; Datapilot's miners don't implement general FD/DC
discovery - they hand-pick six specific, interpretable shapes instead, trading generality for
explainability and a bounded, reviewable rule set.

**2. "Approximate" is not a hack - it's the correct general case.** Real data has exceptions:
a `range` rule with 3 outlier rows out of 50,000 is usually still a meaningful rule, not evidence
the rule is wrong. `evaluate_range`'s `MAX_VIOLATION_RATE = 0.005` and `evaluate_column_comparison`'s
symmetric check already encode this, but as one fixed threshold rather than a deliberate choice.
Pena et al. (2019, DCFINDER) and Livshits et al. (2020) both treat "how approximate is approximate
enough" as a first-class, examinable design decision - the latter shows there isn't one obviously
correct approximation metric, which is exactly WS4's own "which ranking signal" question one level
down.

**3. Scoring/ranking rules for a human reviewer is a distinct problem from finding them.**
Finding 200 statistically valid rules in a database and showing a reviewer 200 rules are different
tasks - FASTDC's own contribution (Chu et al. 2013) wasn't just discovery, it was a scoring
function (support + succinctness) specifically so a human only has to look at the interesting ones.
Deequ (Schelter et al. 2018) and Auto-Validate (Song and He 2021) are industrial precedents for
treating "which checks are worth a person's attention" as its own measured problem, not an
afterthought on top of discovery.

## What WS4 actually delivers
1. Precision@k and recall against ground-truth rules on the dev databases, plus decoy rejection
   (does the miner avoid proposing an obviously-wrong rule planted in the data, e.g.
   `orders.currency` with no real constraint).
2. A comparison of ranking signals - support, succinctness, coverage, violation rate - for which
   one best orders rules the owner would actually confirm, via a human-labeled sample of 100
   mined rules.
3. An answer to "is the LLM better as a meaningfulness filter than as an explainer" - compared
   against today's explain-only use and against a no-LLM ranking baseline.
4. A decision on `status_transition` shape (b): is the single-status-column + `LAG`-derived
   transitions case (currently unimplemented - see the `shortcut:` comment in
   `detect_status_transition_candidates`) common enough in real databases to build, based on what
   the dev/test databases actually contain?
5. A write-guard recall check: when confirmed rules are used to block bad writes, how many
   injected bad writes do they actually catch?

## Common misconceptions
- "More miners (or a general DC-discovery engine) would just find more rules, which is strictly
  better." Chu et al.'s own motivation for scoring is that volume without ranking makes a rule set
  *worse* for a reviewer, not better - WS4's question is which six-miner-plus-LLM-filter
  combination surfaces the rules worth a person's time, not how to find the most rules.
- "A rule with a nonzero violation rate is a bad rule." Pena et al. and Livshits et al. both treat
  approximate (non-zero-violation) constraints as the normal case for real data, not a near-miss to
  be rounded down to "invalid" - today's `MAX_VIOLATION_RATE` already assumes this, but WS4 should
  check whether 0.5% is actually the right cutoff for the data in hand, not just the value already
  in the code.
- "Any LLM call can replace a human label here too." Shankar et al.'s SPADE (already read for WS3
  context, re-read here for its relevance to LLM-output-quality assertions specifically) explicitly
  derives its checks from accumulated *human* judgment on real failures - WS4's own "LLM as
  meaningfulness filter" idea has to be validated against the owner's 100-rule labeled sample
  (item 2 above), the same discipline as the WS3 LLM-as-judge rule, not assumed to transfer.

## Scope note (before any implementation)
The ground-truth comparisons (item 1), the 100-rule human-labeled sample (item 2), and the
write-guard injection test (item 5) all need either labeled data the owner has to produce (the
100-rule sample specifically requires the owner's own judgment, not something this session can
substitute) or a decoy-rule-planting design decision. The `status_transition` shape (b) build
decision (item 4) is a real scope/cost tradeoff, not a research question with one correct answer.
All four are better made with the owner present than guessed at while they're away - consistent
with how WS0's `EVAL_BUDGET_USD`/`--confirm` gate and WS3's BIRD-subset/budget decisions were
already left for the owner, this primer and the verified paper notes are intentionally as far as
WS4 went without them.

**Decision (owner-delegated, 2026-12-08):** item 1 (ground truth/decoy/precision@k) reuses the
Datapilot Store's existing self-generated `ground_truth.json` and decoys via
`tests/evals/test_rule_mining.py`, extended to report precision@k and a deterministic
ranking-signal comparison (does support/succinctness/coverage/violation-rate correlate with
ground-truth presence) - explicitly *not* validated against human preference, since that needs item
2's real human judgment. Item 4 (`status_transition` shape (b)): build it - a bounded,
well-specified, plausibly common real shape (single status column + `LAG`-derived transitions),
cheap to implement and unit-test regardless of whether the current dev/test databases happen to
contain an example. **Items 2 (100-rule human-labeled sample) and 5 (write-guard injected-bad-write
recall) are explicitly NOT delegable** - CLAUDE.md's own rule is that where there's no ground truth,
the owner labels the sample; no amount of owner delegation turns that into something Claude can
substitute for honestly. These stay open, flagged in the handoff note, not guessed at or faked.
