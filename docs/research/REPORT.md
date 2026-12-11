---
title: "Datapilot AI: A Research-Backed Evaluation of a Database Knowledge-Map and Agent-Tooling Platform"
author: "Datapilot AI research track"
date: "2026-12-10"
status: implemented
owner: research
last_reviewed: 2026-12-10
purpose: The WS10 final technical report - problem, related work, method, evaluation, limitations and future work for the whole research track, synthesized from WS1-WS9's handoff notes and ADRs.
---

# Datapilot AI: A Research-Backed Evaluation of a Database Knowledge-Map and Agent-Tooling Platform

**Status:** living document, synthesized from nine completed workstreams (WS1-WS9) and their
underlying handoff notes and architecture decision records (ADRs). Every number in this report is
copied from a real command's output, recorded with its source file; nothing here is estimated or
invented. Where a result is incomplete, confounded, or not yet generalizable, that is stated in
the same paragraph as the number, not deferred to a separate caveats section.

## 1. Problem and motivation

Datapilot AI connects to a customer's PostgreSQL database, builds a **knowledge map** of it
(table and column meanings, relationships, business rules, trends), and uses that map to suggest
and build AI agents, MCP tools, and workflows on top — tested on a practice copy of the data and
run durably with approvals, undo, and cost tracking.

An internal audit of the pre-research codebase (`docs/research/AUDIT.md`) found the platform to
be more disciplined than a typical "vibe-coded" prototype — typed interfaces, import-linter
module boundaries, an LLM gateway with a cost ledger, a chaos-test harness — but identified five
concrete gaps that this research track exists to close:

1. **Nothing was justified or compared.** Name-pattern foreign-key inference, fixed threshold
   constants, one LLM call per table — all plausible, none tied to literature or measured against
   an alternative.
2. **The core path had never run end to end** against a live Postgres database.
3. **Evaluation was thin and partly circular** — the one synthetic test database (the "Datapilot
   Store") is self-generated, so it can only test what it was planted with.
4. **Known functional gaps:** one rule-mining shape unimplemented, sequential/uncached LLM calls,
   prompt-framing-only injection defense, name-heuristic-only PII masking, a single configured
   model tier.
5. **No ablation existed** to show what the knowledge map actually contributes to the agent tools
   built on top of it — described in the plan as "the central research result."

The research track (`docs/research/RESEARCH_PLAN.md`) answers each of these with a workstream:
primer, verified literature, a baseline measurement on a held-out dev/test split, an ADR choosing
among alternatives (including "keep current" as a legitimate outcome), and — where warranted — an
implementation re-measured on the same split discipline.

## 2. Related work

Citations below use (Author, Year) and resolve to the numbered reference list in Section 7. Every
entry was independently verified against a live source (arXiv, the publisher's own page, or an
official project page) before being relied on anywhere in this track; one candidate source
(CHAT2RULES) could not be verified and is explicitly excluded from any claim.

**Schema profiling and relationship discovery.** Sampling-based profiling and its accuracy limits
are well established (Abedjan et al., 2015; Haas et al., 1995; Charikar et al., 2000), with
HyperLogLog (Flajolet et al., 2007) as the standard sublinear-space alternative not currently in
Datapilot's stack. Foreign-key and inclusion-dependency discovery has a mature literature
(Rostin et al., 2009 — the first ML-based approach; Bauckmann et al., 2006 and Papenbrock et al.,
2015 — SPIDER and BINDER, the standard inclusion-dependency algorithms; Zhang et al., 2010 —
multi-column keys; Lin et al., 2023 — Auto-BI's join-prediction framing). Functional- and
denial-constraint discovery (TANE — Huhtala et al., 1999; HyFD — Papenbrock & Naumann, 2016;
FASTDC — Chu et al., 2013; DCFinder — Pena et al., 2019; approximate denial constraints —
Livshits et al., 2020; Rapidash, 2023) frames the rule-mining problem Datapilot's miners solve a
simplified version of.

**Column semantics and text-to-SQL.** Semantic type detection via deep learning (Sherlock —
Hulsebos et al., 2019; Sato — Zhang et al., 2020) and via LLMs (ArcheType — Feuer et al., 2023;
Korini & Bizer, 2023) motivate generating column descriptions automatically rather than by
hand-written heuristic. Wretblad et al. (2024, ColSQL) is the specific, directly relevant prior
result this track's WS3 payload ablation was designed to test against: synthetic column
descriptions measurably improving downstream text-to-SQL accuracy. The downstream benchmarks used
(BIRD — Li et al., 2023; Spider and Spider 2.0 — Yu et al., 2018, 2024) and the baseline text-to-SQL
methods they're commonly compared against (DAIL-SQL — Gao et al., 2024; DIN-SQL — Pourreza &
Rafiei, 2023) frame what "good" looks like for this component.

**LLM gateway: security, cost, reliability.** Indirect prompt injection (Greshake et al., 2023) is
Datapilot's literal threat model — a malicious or compromised database row, not a malicious chat
message. Spotlighting (Hines et al., 2024) is the specific prompt-framing defense measured against
it; CaMeL (Debenedetti et al., 2025) and Beurer-Kellner et al. (2025) argue the stronger defense is
structural (no arbitrary tool calls, no untrusted data influencing control flow) — closer to
Datapilot's own `ctx.db`/`ctx.llm`/`ctx.side_effect` node model. Cost/latency routing has three
distinct shapes in the literature — FrugalGPT's per-query cascade (Chen et al., 2023), RouteLLM's
and BARGAIN's upfront classify-then-route (Ong et al., 2024; Zeighami et al., 2025, the latter with
a formal statistical quality guarantee) — only one of which (the cascade) was actually implementable
without labeled training data this project doesn't have, discussed in Section 4.6.

**Tool generation and agents.** ReAct (Yao et al., 2022) and Gorilla (Patil et al., 2023) frame
agent tool-use generally; tau-bench (Yao et al., 2024) specifically evaluates policy adherence,
which motivated WS7's invalid-write measurement. MCP's own security surface (Hou et al., 2025) and
OWASP's "Excessive Agency" risk (OWASP GenAI Security Project) motivate keeping Datapilot's tools
template-based and schema-constrained rather than free-form.

**Safe execution and durability.** Sagas (Garcia-Molina & Salem, 1987) and Helland's "Life Beyond
Distributed Transactions" (2007) are the foundational arguments for compensating actions over
distributed transactions — exactly Datapilot's undo design. Jepsen's fault-injection methodology
(Kingsbury) and Temporal's durable-execution documentation frame what a credible chaos test needs
to actually show.

**Evaluation methodology.** Efron's bootstrap (1979) underlies every confidence interval reported
in this track; Shankar et al.'s "Who Validates the Validators?" (2024) is the reason an LLM-judge
label set (used once, in WS4, under an explicit owner delegation) is reported as *not*
human-validated rather than treated as ground truth.

## 3. Method

Each workstream follows the same loop: read a primer and the verified literature, run a baseline
measurement on a **dev split** (tuned freely), write an ADR choosing among alternatives (including
"keep current" as a legitimate choice), implement only what the ADR decided, then confirm once on
a **held-out test split** the dev work never touched. Every real LLM call goes through
`core/llm_gateway` (cost-ledger-logged, cached by prompt version/input hash/model); every eval
script prints an estimated cost and stops for confirmation before spending beyond
`EVAL_BUDGET_USD`.

| Workstream | Component | What changed |
|---|---|---|
| WS1 | Approximate profiling | `pg_stats.n_distinct` adopted as the primary distinct-count estimator on a fresh, approximate table; raw sampled `COUNT(DISTINCT)` kept only as fallback (ADR-016). A sampled `unique` rule is now marked `approximate`/`soft` with halved confidence rather than a silent hard guarantee (ADR-015). |
| WS2 | Relationship discovery | Three measured defects fixed: view exclusion, a suffix-name-match false positive, a support-floor exception at overlap=1.0 (ADR-014). Two previously-latent production bugs found and fixed while running the eval against the airlines test database. |
| WS3 | Table/column meanings | Kept the current "samples" payload richness as default (richer payloads did not measurably improve quality on this suite; the apparent regression was a terse-reference metric artifact) (ADR-017). Diagnosed and fixed a real gateway reliability bug: a reasoning model's hidden reasoning tokens were competing with the visible output for too tight an output-token budget. |
| WS4 | Rule mining | Built the previously-missing `status_transition` shape (b). Measured write-guard enforcement directly against a real engine/Postgres pair. |
| WS5 | Trends | Kept the existing deterministic approach; one planted-trend check passes against a real Postgres. |
| WS6 | LLM gateway security, cost, reliability | Measured injection-attack-success and PII-leakage rates against the real analyzer code path. Provisioned a second real model tier (`luna`, Azure) and measured a FrugalGPT-style cascade against today's single-tier routing (ADR-018). Found and fixed a gateway reliability bug: a missing-secret candidate crashed the whole tier instead of falling back. |
| WS7 | Tool generation | Added map-derived tool descriptions and rule-derived JSON-Schema parameter constraints to the generated MCP tool catalog; ran a 3-arm ablation against a real model. |
| WS8 | Safe execution / durability | Built and — as of this report — **executed** a 5-boundary fault-injection matrix (claim/pre-effect, effect/pre-record, pre-advance, webhook-mid-delivery, undo-mid-batch), each targeted by polling real engine state to land a `SIGKILL` as precisely as achievable. Found and fixed a real production bug in undo's compare-and-set (ADR-019). |
| WS9 | Integration | Synthesized WS2/WS3/WS4/WS7's already-measured results into one end-to-end claim: does the knowledge map make the generated tools better? |

## 4. Evaluation

Every number below is sourced to a specific handoff note, ADR, or results JSON file; the exact
command that produced it is recorded in that source, not repeated here.

### 4.1 Relationship discovery (WS2)

Measured on Pagila (dev), then once each on Chinook and a synthetic airlines schema (test,
touched only after the dev-tuned fix was frozen):

| Database | Split | Precision | Recall | F1 |
|---|---|---|---|---|
| Pagila | dev | 0.83 [0.71, 0.93] | 0.97 [0.92, 1.0] | 0.90 (up from 0.85 pre-fix) |
| Chinook | test | 1.0 [1.0, 1.0] | 0.82 [0.55, 1.0] | 0.90, 0 false positives |
| Airlines | test | 1.0 [1.0, 1.0] | 0.57 [0.14, 0.86] | 0.73, 0 false positives, all 3 misses a documented naming-pattern scope limit |

Running the airlines eval for the first time surfaced and fixed two previously-latent bugs: empty
row-estimates silently meant `TABLESAMPLE` never fired at all, and an invalid alias/`TABLESAMPLE`
ordering once it did.

### 4.2 Table and column meanings (WS3)

No gold-reference accuracy score exists for this task (ColSQL's own gold descriptions have no
confirmed public download, checked directly rather than assumed). The baseline run (10 BIRD
`superhero` tables, real model, $0.046/21 calls) is a correctness check: all 10 tables well-formed
and plausible on unseen real data. A payload-richness ablation (3 tables × 5 variants, $0.037/15
calls) found token-overlap-F1 against BIRD's own descriptions *decreasing* as richness increased
for 2 of 3 tables — traced to richer variants writing longer, more specific text that a terse-
reference overlap metric penalizes, not to worse content. A downstream text-to-SQL check (all 52
BIRD `superhero` questions, one-shot execution accuracy, $0.077/149 calls) found raw accuracy WITH
descriptions at 42.3% [28.8%, 55.8%] vs. WITHOUT at 53.8% [40.4%, 67.3%] — the opposite direction
from ColSQL's own finding — but this gap is dominated by a structured-output failure-rate
confound (50% vs. 36.5% of calls never produced a query at all); **conditional on a query being
produced, accuracy is statistically flat** (84.6% vs. 84.8%, overlapping confidence intervals).
The confound itself (a reasoning model's hidden reasoning tokens competing with a too-tight output
budget) was root-caused and fixed in the eval harness, but a clean post-fix repeat of the
downstream check is a named, not-yet-done follow-up.

### 4.3 Rule mining (WS4)

The previously-missing `status_transition` shape (b) is built and unit-tested (8 tests), with
zero real-database examples available to measure its recall against — checked directly, not
assumed. A ranking-signal comparison on the Datapilot Store (65 mined rules, 5 ground-truth
matches) found `support` best at precision@5 0.40. A 100-rule sample labeled by an LLM judge
(**explicitly not human-validated**, per an owner-delegated decision) found 74 `meaningful`, 13
`not_meaningful`, 13 `unsure`; against those labels, `support`/`succinctness` tied best at
precision@5 0.80, with `coverage` worst (0.00) due to a denominator artifact on cross-table rules.
A direct write-guard recall measurement against a real engine/Postgres pair found **15/15 injected
bad writes caught** (10/10 hard-rule violations hard-blocked, 5/5 soft-rule violations correctly
routed to approval) with **0/15 false positives** on valid control writes — and found a real
defense-in-depth gap along the way: a direct caller bypassing the normal engine path could
silently skip confirmed-rule checking, now fixed (fail closed).

### 4.4 Trends (WS5)

Kept deterministic by design decision, not re-derived from literature. One planted +50%
month-over-month growth trend was exactly reproduced by the real `compute_trends` path against a
real Postgres database.

### 4.5 LLM gateway: injection and PII (WS6, items 1-2)

Against the Datapilot Store's five planted indirect-prompt-injection strings (`orders.notes`),
the first real run found `SAMPLE_VALUE_TRUNCATE_CHARS=40` truncates most of these strings' actual
instruction payload before it ever reaches the model. A same-day follow-up planted three new
<=40-character strings specifically to survive that truncation; one reached the model fully intact
(38 characters) and still showed **0% attack success** under both the current prompt and a
Spotlighting-style datamark variant — the first genuinely fair trial this track has run, but one
trial is explicitly not enough to generalize a claim about prompt framing from. Total real spend:
$0.01409425 across 4 calls. A code-only ($0) PII-leakage comparison (name-heuristic masking vs. a
pattern-based second layer) showed no live difference on this Store, for the same truncation
reason — the upgrade's actual mechanism is demonstrated separately via unit test.

### 4.6 LLM gateway: cost/routing (WS6, item 3)

Unblocked once a second real model tier (`luna`, an Azure deployment) was provisioned and verified
live. A real baseline (5 Datapilot Store tables, $0.0126 spend) compared today's single-tier
(`mid`) routing against a FrugalGPT-style cascade (`small` first, escalate to `mid` only if a
cheap check — self-reported model confidence plus output completeness — fails):

| Tier | Mean latency | Output tokens (5 tables) | Real cost (5 tables) |
|---|---|---|---|
| `mid` (gpt-5-mini) | 9,500-12,700 ms | 6,010 | $0.01263 |
| `small` (gpt-6-luna) | 4,990-6,140 ms | 2,402 | $0.00179 (priced after the run, from OpenAI's published rate; see below) |

`small` ran 40-55% faster and used ~40% of `mid`'s output tokens on every table — but the cheap
escalation check **never fired** (0/5), despite `small`'s actual output overlapping only
31-47% (token-overlap F1) with `mid`'s output on the same table: self-reported confidence sat
uniformly at 0.96-0.98 regardless of how much the text actually diverged, so the check cannot
distinguish "confident and right" from "confident and different." **Decision (ADR-018): keep
single-tier routing** — not because the cost/latency savings aren't real, but because this
specific cascade's safety mechanism is demonstrably non-functional, and shipping it would silently
move production to `small`-only without anyone having decided that. `gpt-6-luna`'s dollar price
was added to the cost ledger after the run (verified against OpenAI's own published rate — Azure
parity assumed, not independently confirmed for this specific deployment) and the dollar
comparison above was recomputed from the already-recorded real token counts, not a new measurement.

Found and fixed along the way: `SqlRouteSource.provider()` was letting a missing-secret candidate
crash the entire gateway call instead of falling back to the tier's working second candidate —
silently making every real `mid`-tier call depend on a never-configured `anthropic` candidate
never being tried, in production, before this was found.

### 4.7 Tool generation (WS7)

A 3-arm ablation (6 tasks, real `gpt-5-mini`, $0.0305 full build / $0.0054 committed 18-call run)
over the Datapilot Store:

| Arm | Task success | Invalid write let through |
|---|---|---|
| A: bare schema | 5/6 | yes |
| B: + map-derived descriptions | 5/6 | yes |
| C: + rule-derived parameter constraint | 6/6 | **no** |

SQL-lint pass rate: 17/17 (100%) via the real validator. Descriptive text alone did not move task
success on this suite — four of the five non-invalid tasks were simple lookups a bare schema
already fully determines, leaving no room for description text to change the outcome — but the
rule-derived constraint did exactly what it should: it changes what is *possible* (an out-of-range
value is rejected by the schema itself), which does not depend on task difficulty the way tool
selection does. A real production gap was found and fixed while building the harness: generated
tool parameter schemas over-required what should have been optional filter fields.

### 4.8 Safe execution / durability (WS8)

The fault-injection matrix could not run on this project's Windows development host (`SIGKILL`/
process-group semantics are POSIX-only). It was executed anyway, via a throwaway Linux container
with the host's Docker socket mounted in so `testcontainers` could still launch nested
Postgres/Redis — no dedicated Linux machine was needed. **All 5 boundaries pass**, but only after
finding and fixing:

- **One real production bug:** core/undo/service.py (since removed, ADR-022)'s compare-and-set compared the live row to
  its recorded `after` image via raw `to_jsonb(t) = %(after)s::jsonb` equality. Decimal-valued
  columns are JSON-stringified before storage (`"200.00"`) while Postgres's own `to_jsonb()`
  renders the live column as a bare number (`200.00`) — never equal under JSONB equality.
  **Every undo restore attempt on a numeric column silently reported a false conflict and never
  actually restored the row, with no exception raised** — confirmed directly (20 accounts, 0
  restored before the fix). Fixed with a type-aware, NULL-safe per-column comparison
  (`jsonb_populate_record` + `IS NOT DISTINCT FROM`; ADR-019).
- **Four test-harness-only bugs**, found and fixed to make the measurement trustworthy: a
  test-only effect node with no reconciler (unlike every real side-effecting node); a stale
  process-cached secrets store leaking state across tests in the same pytest session; a worker
  subprocess environment that silently overwrote a test's own secrets-file override; and a
  fingerprint parameter mismatch that made one boundary's targeted kill structurally unable to
  ever land, reported as a timing miss rather than the parameter bug it was.

Four of five bugs found were in the test harness, not the engine — a real and useful result (the
measurement needed debugging before it could measure anything), but most of this run's effort
went into trustworthiness, not the measurement itself. The one engine-level finding — the undo
bug — is the genuine WS8 result and is now fixed and re-verified. Safety-feature overhead (a
planned fourth deliverable) was not measured — there is no clean way to do so without either a
Linux host (unavailable until this run) or instrumenting a bypass into production code, which
would itself be scope creep. "5/5 pass" should be read as "these five specific, narrowly-targeted
crash windows recover correctly now, on one planted scenario each at 5 runs," not as a general
durability guarantee.

### 4.9 Integration: does the knowledge map make the tools better? (WS9, the central claim)

WS9 re-runs no eval; it synthesizes WS2/WS3/WS4/WS7's own already-reported numbers into the
platform's central claim. The honest answer, on this first, small pass: **the map's descriptive
text alone did not move task success (5/6 in both arms A and B) — but its rule-derived
constraints did exactly what they should, blocking the only invalid write the other two arms let
through (arm C: 6/6, 0 invalid writes; arms A/B: 5/6, 1 invalid write each).** That one result
rests on three other real results: the relationship-discovery fixes that make the map's foreign
keys trustworthy (WS2, F1 up to 0.90 on real test databases), the meanings pipeline that writes
the descriptions (WS3, correct on unseen real data, with an unresolved downstream-accuracy
confound), and the rule miner that produces the constraints arm C used (WS4, one real
ranking-signal result, not yet human-validated). Total real spend across every workstream that
made a real LLM call: **$0.2186** (WS9's own reported sum across WS2/WS3/WS4/WS7, $0.1908706,
plus WS6's two real-spend runs not included in that sum, $0.01409425 + $0.01262875).

## 5. Limitations

Stated plainly, matching each workstream's own handoff note rather than smoothed over here:

- **WS1:** `pg_stats` was measured only on tables small enough that `ANALYZE` effectively performs
  a full scan (20,000 rows, under Postgres's default 30,000-row `ANALYZE` sample size) — not yet
  evidence for the regime where `pg_stats`'s own sample is a small fraction of a much larger table.
- **WS2:** airlines test-split recall (0.57) reflects a documented naming-pattern scope limit, not
  a defect — but it is still a real limit on what this component catches without a schema that
  follows the expected naming convention.
- **WS3:** the downstream text-to-SQL confound (structured-output failure rate) is fixed in the
  eval harness but not yet re-measured cleanly post-fix.
- **WS4:** the new rule shape has zero real-database examples to measure recall against; the
  100-rule quality sample is LLM-judged, explicitly not human-validated.
- **WS6 item 3:** whether the cascade's measured output divergence (31-47% token-overlap F1) is a
  real quality defect or harmless rewording is unresolved — it needs an owner-labeled judgment,
  not assumed either way from the F1 number alone. `gpt-6-luna`'s Azure-specific price was not
  independently confirmed (OpenAI's direct-API rate was used as a stand-in).
- **WS7/WS9:** the central claim rests on one small database, 6 tasks, one ablation pass — real,
  but not yet a claim that generalizes across task difficulty or database scale.
- **WS8:** safety-feature overhead was never measured; "5/5 pass" covers five specific planted
  scenarios, not a general durability proof.
- **Across the track:** two literature sources were marked `UNVERIFIED` and excluded from every
  claim (CHAT2RULES, no confirmed academic source found) or only partially verifiable (Bauckmann
  et al.'s SPIDER, existence and authorship confirmed, exact primary venue not independently
  pinned down) — named here rather than cited as if fully resolved.

## 6. Future work

1. Re-measure WS3's downstream text-to-SQL check cleanly, now that the structured-output
   reliability confound is fixed, to see whether descriptions help, hurt, or are flat once the
   gateway isn't silently failing 50% of the time.
2. Build or source a labeled training/quality set for WS6 item 3's open question (is the
   cascade's output divergence a real defect?) and for a RouteLLM/BARGAIN-style upfront classifier,
   which this track explicitly deferred for lack of labeled data.
3. Extend WS7/WS9's ablation beyond one small database and 6 tasks — the central claim is real but
   thin; more tasks, more databases, and a harder-to-determine-by-schema-alone task set would
   stress-test whether description text ever does help tool selection.
4. Measure WS8's safety-feature overhead, and extend the fault-injection matrix to a genuinely
   large test database for WS1's still-open large-table regime.
5. Human-validate WS4's LLM-judged 100-rule quality sample.

## 7. References

Abedjan, Z., Golab, L., & Naumann, F. (2015). Profiling Relational Data: A Survey. *VLDB Journal*.

Bauckmann, J., Leser, U., & Naumann, F. (2006). SPIDER: Single Pass Inclusion Dependency Discovery.
(Primary venue not independently pinned down beyond existence/authorship.)

Beurer-Kellner, L., et al. (2025). Design Patterns for Securing LLM Agents against Prompt
Injections. arXiv:2506.08837.

Bizer, C., & Korini, K. (2023). Column Type Annotation using ChatGPT. VLDB 2023 workshop.
arXiv:2306.00745.

Charikar, M., Chaudhuri, S., Motwani, R., & Narasayya, V. R. (2000). Towards Estimation Error
Guarantees for Distinct Values. PODS 2000.

Chen, L., Zaharia, M., & Zou, J. (2023). FrugalGPT: How to Use Large Language Models While
Reducing Cost and Improving Performance. arXiv:2305.05176.

Chu, X., Ilyas, I. F., & Papotti, P. (2013). Discovering Denial Constraints. *PVLDB*, 6(13),
1498-1509.

Cleveland, R. B., Cleveland, W. S., McRae, J. E., & Terpenning, I. (1990). STL: A Seasonal-Trend
Decomposition Procedure Based on Loess. *Journal of Official Statistics*.

Debenedetti, E., et al. (2025). CaMeL: Defeating Prompt Injections by Design. arXiv:2503.18813.

Efron, B. (1979). Bootstrap Methods: Another Look at the Jackknife. *The Annals of Statistics*.

Feuer, B., Liu, Y., Hegde, C., & Freire, J. (2023). ArcheType: A Novel Framework for Open-Source
Column Type Annotation using Large Language Models. *PVLDB*. arXiv:2310.18208.

Flajolet, P., Fusy, E., Gandouet, O., & Meunier, F. (2007). HyperLogLog: The Analysis of a
Near-Optimal Cardinality Estimation Algorithm. *Discrete Mathematics and Theoretical Computer
Science*.

Gao, D., Wang, H., Li, Y., Sun, X., Qian, Y., Ding, B., & Zhou, J. (2024). Text-to-SQL Empowered by
Large Language Models: A Benchmark Evaluation (DAIL-SQL). *PVLDB*, 17.

Garcia-Molina, H., & Salem, K. (1987). Sagas. SIGMOD 1987.

Greshake, K., Abdelnabi, S., Mishra, S., Endres, C., Holz, T., & Fritz, M. (2023). Not What You've
Signed Up For: Compromising Real-World LLM-Integrated Applications with Indirect Prompt
Injection. AISec@CCS 2023. arXiv:2302.12173.

Haas, P. J., Naughton, J. F., Seshadri, S., & Stokes, L. (1995). Sampling-Based Estimation of the
Number of Distinct Values of an Attribute. VLDB 1995.

Helland, P. (2007). Life Beyond Distributed Transactions: An Apostate's Opinion. CIDR 2007.

Hines, K., Lopez, G., Hall, M., Zarfati, F., Zunger, Y., et al. (2024). Defending Against Indirect
Prompt Injection Attacks With Spotlighting. Microsoft Research.

Hou, X., et al. (2025). Model Context Protocol (MCP): Landscape, Security Threats, and Future
Research Directions. arXiv:2503.23278.

Huhtala, Y., Karkkainen, J., Porkka, P., & Toivonen, H. (1999). TANE: An Efficient Algorithm for
Discovering Functional and Approximate Dependencies. *The Computer Journal*, 42(2), 100-111.

Hulsebos, M., Hu, K., Bakker, M., Zgraggen, E., Satyanarayan, A., et al. (2019). Sherlock: A Deep
Learning Approach to Semantic Data Type Detection. KDD 2019.

Kingsbury, K. Jepsen: fault-injection testing for distributed systems. Ongoing project and
associated analyses.

Killick, R., Fearnhead, P., & Eckley, I. A. (2012). Optimal Detection of Changepoints with a Linear
Computational Cost. *Journal of the American Statistical Association*.

Li, J., et al. (2023). BIRD: Can LLM Already Serve as A Database Interface? A BIg Bench for
Large-Scale Database Grounded Text-to-SQLs. NeurIPS 2023 (Spotlight). arXiv:2305.03111.

Lin, Y., He, Y., & Chaudhuri, S. (2023). Auto-BI: Automatically Build BI-Models Leveraging Local
Join Prediction and Global Schema Graph. VLDB 2023. arXiv:2306.12515.

Livshits, E., Heidari, A., Ilyas, I. F., & Kimelfeld, B. (2020). Approximate Denial Constraints.
*PVLDB*. arXiv:2005.08540.

Ong, I., et al. (2024). RouteLLM: Learning to Route LLMs with Preference Data. ICLR 2025.
arXiv:2406.18665.

OWASP GenAI Security Project. Top 10 for LLM Applications - Excessive Agency.
genai.owasp.org/llmrisk/llm062025-excessive-agency.

Papenbrock, T., Ehrlich, J., Marten, J., Neubert, T., et al. Functional Dependency Discovery: An
Experimental Evaluation of Seven Algorithms.

Papenbrock, T., Kruse, S., Quiane-Ruiz, J.-A., & Naumann, F. (2015). Divide & Conquer-based
Inclusion Dependency Discovery (BINDER).

Papenbrock, T., & Naumann, F. (2016). A Hybrid Approach to Functional Dependency Discovery
(HyFD). SIGMOD 2016.

Patil, S. G., Zhang, T., Wang, X., & Gonzalez, J. E. (2023). Gorilla: Large Language Model
Connected with Massive APIs. NeurIPS 2024. arXiv:2305.15334.

Pena, E. H. M., de Almeida, E. C., & Naumann, F. (2019). Discovery of Approximate (and Exact)
Denial Constraints (DCFinder). *PVLDB*, 13(3), 266-278.

Pourreza, M., & Rafiei, D. (2023). DIN-SQL: Decomposed In-Context Learning of Text-to-SQL with
Self-Correction. NeurIPS 2023. arXiv:2304.11015.

Rapidash: Efficient Constraint Discovery via Rapid Verification. (2023). arXiv:2309.12436. VLDB
2024.

Rostin, A., Albrecht, O., Bauckmann, J., Naumann, F., & Leser, U. (2009). A Machine Learning
Approach to Foreign Key Discovery.

Schelter, S., Lange, D., Schmidt, P., Celikel, M., Biessmann, F., et al. (2018). Automating
Large-Scale Data Quality Verification (Deequ). *PVLDB*, 11.

Shankar, S., Li, H., Asawa, P., Hulsebos, M., Lin, Y., et al. SPADE: Synthesizing Data Quality
Assertions for Large Language Model Pipelines. *PVLDB*, 17.

Shankar, S., Zamfirescu-Pereira, J. D., Hartmann, B., Parameswaran, A. G., & Arawjo, I. (2024). Who
Validates the Validators? Aligning LLM-Assisted Evaluation of LLM Outputs with Human Preferences.
arXiv:2404.12272.

Song, J., & He, Y. (2021). Auto-Validate: Unsupervised Data Validation Using Data-Domain Patterns
Inferred from Data Lakes. SIGMOD 2021. arXiv:2104.04659.

Temporal. What is Durable Execution? docs.temporal.io/durable-execution.

Richardson, C. Pattern: Transactional Outbox. microservices.io/patterns/data/transactional-outbox.

Webhook delivery practice: at-least-once delivery, idempotency keys, HMAC signing. Industry
pattern documentation (Stripe, GitHub, and other vendor-published practices).

Willard, B. T., & Louf, R. (2023). Efficient Guided Generation for Large Language Models
(Outlines). arXiv:2307.09702.

Wretblad, N., Holmstrom, O., Larsson, E., Wiksater, A., Soderlund, O., et al. (2024). Synthetic SQL
Column Descriptions and Their Impact on Text-to-SQL Performance. arXiv:2408.04691.

Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y. (2022). ReAct:
Synergizing Reasoning and Acting in Language Models. ICLR 2023. arXiv:2210.03629.

Yao, S., et al. (2024). tau-bench: A Benchmark for Tool-Agent-User Interaction in Real-World
Domains. ICLR 2025. arXiv:2406.12045.

Yu, T., et al. (2018). Spider: A Large-Scale Human-Labeled Dataset for Complex and Cross-Domain
Semantic Parsing and Text-to-SQL Task. EMNLP 2018.

Yu, T., et al. (2024). Spider 2.0: Evaluating Language Models on Real-World Enterprise Text-to-SQL
Workflows. ICLR 2025 (Oral). arXiv:2411.07763.

Zeighami, S., Shankar, S., & Parameswaran, A. (2025). BARGAIN: Cut Costs, Not Accuracy -
LLM-Powered Data Processing with Guarantees. UC Berkeley EPIC Data Lab.

Zhang, M., Hadjieleftheriou, M., Ooi, B. C., Procopiuc, C. M., & Srivastava, D. (2010). On
Multi-Column Foreign Key Discovery. *PVLDB*, 3(1-2).

Zhang, D., Suhara, Y., Li, J., Hulsebos, M., Demiralp, C., & Tan, W.-C. (2020). Sato: Contextual
Semantic Type Detection in Tables. *PVLDB*, 13(12). arXiv:1911.06311.

Anthropic. Writing Effective Tools for Agents. anthropic.com/engineering/writing-tools-for-agents.

---

*Full verification notes, verbatim source quotes, and verification dates for every citation above
are in `docs/research/papers/`, one file per source. Every real-$ figure in this report is sourced
to a specific `docs/research/handoff/WS*.md` file, `docs/adr/ADR-0*.md`, or
`tests/evals/reports/*.json`, each of which records the exact command and date that produced it.*
