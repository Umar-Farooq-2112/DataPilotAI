---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Master plan for the research upgrade track; source of truth for WS0-WS10 workstreams.
---
# Datapilot AI: Research-Backed Upgrade Plan

Purpose: audit every part of Datapilot, find what the literature says about it, upgrade it where the evidence supports that, measure the result, and be able to defend every choice. This file is the master plan. Claude Code should read it first and follow section 2 for every workstream.

Status key for papers: **V** = seen in a web search while writing this plan (still re-verify before citing), **T** = from memory, must be verified before it is cited anywhere.

---

## 1. Where you actually are (from AUDIT.md)

The audit shows the codebase is more disciplined than "vibe coded": specs and ADRs, import-linter boundaries, strict typing, an LLM gateway with cost ledger, a chaos test directory, and an offline eval harness with ground truth. The real gaps are different:

1. **Nothing is justified or compared.** The techniques (name-pattern FK inference, threshold constants, one LLM call per table) are plausible but not tied to literature or measured against alternatives.
2. **The core path was never run end to end** (persist and engine run against a live Postgres). This is the first thing to fix.
3. **Evaluation is thin and partly circular.** The Datapilot Store ground truth comes from your own generator, so it can only test what you planted. You need external schemas and a held-out split.
4. **Known functional holes:** `status_transition` shape (b) is not implemented, LLM calls are sequential and uncached, injection defense is framing text only, PII masking is a name heuristic, only one LLM tier is configured.
5. **No ablations yet.** Nobody can say what the knowledge map adds to the generated tools. That ablation is the central research result.

The honest goal is not "use fancier techniques." It is "for each component, know the alternatives, measure, keep what wins, and write down why." A negative result (the simple heuristic was fine) is a valid, defensible outcome.

---

## 2. Operating protocol for Claude Code (the research-first loop)

For every workstream (WS), follow these steps in order. Do not skip ahead.

1. **Primer first.** Write `docs/research/primers/WSx-<topic>.md` (1-2 pages, plain language) explaining the concepts the owner must understand. Then stop and ask the owner to confirm they have read it. Ask 3 short questions and wait for answers before coding.
2. **Read the papers.** Use web search and fetch to read the sources listed for the WS (abstract, method, evaluation, limitations at minimum). Never cite from memory. For each paper write `docs/research/papers/<key>.md`: full citation, URL, one-paragraph method summary, what it claims, what its evaluation actually shows, limits, and "applies to Datapilot because / does not apply because." If a source cannot be verified, mark it `UNVERIFIED` and do not rely on it.
3. **Baseline.** Tag the current behavior (`git tag baseline-WSx`), run the eval on the dev split, and save results to `docs/research/results/WSx-baseline.json`. Nothing gets "improved" without a baseline number.
4. **Decision record.** Write `docs/adr/NNN-<decision>.md`: problem, 2-4 candidate approaches from the literature (include "keep current"), evidence for each, chosen option, expected effect, risks, what result would make us reverse the decision.
5. **Implement behind a flag** (config or prompt version) so v0 and v1 can run side by side.
6. **Evaluate** per the WS eval spec: dev split to tune, test split once to report. Include confidence intervals (section 3). Save to `docs/research/results/WSx-<variant>.json`.
7. **Handoff note.** Write `docs/research/handoff/WSx.md` using the template in section 6. Update the traceability matrix (section 7).
8. **Defense check.** Ask the owner 5 questions a reviewer might ask about this WS, wait for answers, and correct gaps.

Rules:
- Do not invent numbers, results, citations, or dataset properties. If a command was not run, say so.
- Do not change a test-split result after seeing it. If the method changes, report it as a new variant.
- Keep code changes small and reviewable. One workstream per branch.
- Stop and ask before any step that would spend more than the eval budget (section 3).

---

## 3. Evaluation integrity and budget

**Splits.** Split by database, not by rows. Dev databases are used to tune thresholds and prompts. Test databases are touched once per reported variant.

- Dev candidates: Datapilot Store (small), Pagila.
- Test candidates: Chinook, airlines, TPC-H (and a small BIRD/Spider subset converted to Postgres, if the conversion is cheap).
- Datapilot Store is synthetic and self-generated. Use it for unit-level checks and injection tests, not as the headline result.

**Statistics.** Report precision, recall, F1 with 95% bootstrap confidence intervals (resample columns, tables, or tasks, whichever is the unit). For paired comparisons of two variants on the same items use a paired bootstrap or McNemar's test. With small test sets, say so and show the interval rather than only the mean.

**Human labels.** Where there is no ground truth (for example, rules surfaced by the miners), the owner labels a random sample (about 100 items, blind to which variant produced them). LLM-as-judge may supplement but must be checked against those human labels.

**Budget policy (LLM spend).**
- Use the configured `gpt-5-mini` deployment for everything unless a comparison needs another model.
- Set `EVAL_BUDGET_USD` (owner chooses the number). Every eval script prints an estimated token count and cost first, then proceeds only if under budget.
- Cache every LLM call by (prompt version, input hash, model). Re-runs must be free.
- Prefer deterministic computation. The LLM is used only where meaning is needed.
- Read costs from the existing `CostEntry` ledger and OTel metrics. Report tokens and cost per experiment.
- Develop on tiny subsets (a few tables), then scale to the full dev set, then run test once.

---

## 4. Workstreams

Priorities: **P0** must finish before applying, **P1** next, **P2** after.

### WS0 (P0). Foundation: run it, freeze it, measure it

- **Now:** persist and engine path never run end to end (audit blocker 1). Eval harness exists only for rule mining.
- **Do:** run the full analysis workflow on a live Postgres, fix what breaks, tag `baseline-v0`. Extend `tests/evals/` into a generic runner (e.g. `tools/kb_eval/run.py`) that takes any Postgres DB plus a ground-truth file and writes JSON to `tests/evals/reports/`. Add the dev/test database lists, a metrics module (P/R/F1, bootstrap CI), and the budget guard.
- **Read:** Abedjan, Golab, Naumann, "Profiling relational data: a survey" (VLDB Journal 2015) **T**; Efron, bootstrap methods **T**; Papenbrock et al., "Functional dependency discovery: an experimental evaluation of seven algorithms" (VLDB 2015) **T** (as a model of rigorous comparison).
- **Done when:** one command reproduces baseline numbers for all components on all databases.
- **Learn:** precision/recall/F1, confidence intervals, why splitting by database matters.

### WS1 (P1). Profiling and sampling

- **Now:** bounded queries, `TABLESAMPLE BERNOULLI` above 1M rows, results flagged `approximate`.
- **Read:** Abedjan 2015 (profiling taxonomy) **T**; Haas et al., "Sampling-based estimation of the number of distinct values of an attribute" (VLDB 1995) **T**; Charikar et al., "Towards estimation error guarantees for distinct values" (PODS 2000) **T**; Flajolet et al., HyperLogLog (2007) **T**; PostgreSQL docs on `pg_stats` and `ANALYZE` (free statistics already in the database).
- **Questions:** how wrong are sampled distinct counts? Can a sample prove uniqueness or an allowed-values set? (It cannot; it can only disprove.) Are there statistics Postgres already provides for free?
- **Candidate upgrades:** reuse `pg_stats` where fresh; never derive uniqueness, FK, or closed-set claims from a sample alone, verify with a bounded exact query; attach error bars to estimated counts.
- **Eval:** estimation error vs exact values on large tables; false-positive rate of `unique`/`allowed_values` rules under sampling vs full scan.
- **Learn:** sampling bias, why distinct counts are hard to estimate, what `ANALYZE` stores.

### WS2 (P0). Relationship discovery

- **Now:** name pattern plus type compatibility; verified by overlap >= 0.99, parent unique, child >= 100 non-null rows; confidence = overlap x min(1, support/1000).
- **Read:** Rostin et al., "A machine learning approach to foreign key discovery" (WebDB 2009) **T**; Zhang et al., "On multi-column foreign key discovery" (VLDB 2010) **T**; Lin, He, Chaudhuri, "Auto-BI" (VLDB 2023) **V** (local join prediction plus global schema-graph optimization, k-MCA); inclusion-dependency discovery, SPIDER (Bauckmann et al. 2006) and BINDER (Papenbrock et al., VLDB 2015) **T**.
- **Questions:** how often do integer surrogate keys overlap by coincidence (all `id` columns in 1..N contain each other)? Does the current rule produce those false positives? Does a global view (each column has at most one parent, join graph is tree-like) fix errors that pairwise scoring cannot?
- **Candidate upgrades:** (a) keep current; (b) richer pairwise features (name similarity, containment in both directions, cardinality ratio, value-distribution similarity, key-likeness) with a small learned or tuned combiner, no LLM; (c) add a global consistency step in the spirit of Auto-BI; (d) LLM only to adjudicate ambiguous candidates. Compare all.
- **Eval:** hide declared FKs on Pagila, Chinook, airlines, TPC-H; recover them; report precision/recall/F1 per variant, plus failure analysis by type (composite keys, surrogate-id collisions, cross-schema).
- **Learn:** inclusion dependencies, foreign keys vs joinability, spurious containment, a short intuition for arborescences/graph optimization.

### WS3 (P0). Table and column meanings

- **Now:** one LLM call per table (`mid` tier), payload of stats and samples, JSON-schema output, no cache, no temperature or reasoning setting.
- **Read:** Wretblad et al., "Synthetic SQL column descriptions and their impact on text-to-SQL performance" (arXiv 2408.04691, ColSQL) **V**; BIRD (Li et al., NeurIPS 2023) **T**; Spider (Yu et al., EMNLP 2018) **T**; Sherlock (Hulsebos et al., KDD 2019) **T** and Sato (Zhang et al., VLDB 2020) **T** for semantic column types; Korini and Bizer, column type annotation with ChatGPT (2023) **T**; Feuer et al., ArcheType (2023) **T**; Zheng et al., "Judging LLM-as-a-judge" (NeurIPS 2023) **T**; Shankar et al., "Who validates the validators?" (UIST 2024) **V**.
- **Questions:** which signals matter (names only, plus stats, plus samples, plus relationships, plus neighbor tables)? When are descriptions useless (already clear names) vs valuable (opaque names)? Do descriptions improve downstream SQL or tool quality? Can the model abstain?
- **Candidate upgrades:** deterministic semantic-type pre-pass (email, UUID, currency, timestamps, status-like enums) so the LLM fills only ambiguous items; payload ablation; add relationship and neighbor context; allow an explicit "unknown"; prompt `v2` and caching by content hash; low reasoning effort if the deployment supports it; bounded parallelism.
- **Eval:** description quality vs ColSQL gold descriptions (the benchmark does not need Postgres, only schema/value payloads); downstream text-to-SQL execution accuracy on a BIRD subset with vs without generated descriptions using the same model; semantic-type and PII accuracy on labeled columns; tokens and cost per variant. Validate any LLM-judge scores against your own labels.
- **Learn:** schema linking and text-to-SQL basics, LLM-as-judge pitfalls (position/verbosity bias), what a semantic type is.

### WS4 (P0/P1). Rule mining and ranking

- **Now:** six miners (`allowed_values`, `range`, `unique`, `not_null`, `status_transition` shape (a) only, `column_comparison`); LLM writes explanations only; confirm/edit/reject workflow with recomputed evidence.
- **Read:** Chu, Ilyas, Papotti, "Discovering denial constraints" (VLDB 2013, FASTDC, scoring rules for user validation) **V**; Pena, de Almeida, Naumann, "Discovery of approximate (and exact) denial constraints" (VLDB 2019) **V**; Livshits et al., "Approximate denial constraints" (arXiv 2005.08540) **V**; Rapidash (arXiv 2309.12436) **V**; TANE (Huhtala et al. 1999) **T** and HyFD (Papenbrock and Naumann, SIGMOD 2016) **T** for functional dependencies; Schelter et al., Deequ (VLDB 2018) **T**; Song and He, Auto-Validate (SIGMOD 2021) **V** (appears in the Microsoft data-preparation publication list); Shankar et al., SPADE (VLDB 2024) **V**. Recent LLM-based rule generation (e.g. CHAT2RULES) was seen only in patent text: search for the academic paper and mark UNVERIFIED if none is found.
- **Questions:** how many mined rules are meaningful? Which ranking signal (support, succinctness, coverage, violation rate) best orders them? How do noisy or dirty data affect exact vs approximate rules? Is the LLM better as a filter ("business-meaningful or accidental?") than as an explainer?
- **Candidate upgrades:** implement `status_transition` shape (b) (single status column plus timestamp, via `LAG`); approximate rules with an explicit violation-rate tolerance; ranking with FASTDC-style interestingness; rule subsumption and dedup; LLM as a classifier of meaningfulness (compared with a no-LLM ranking); explain only the top-k rules (cost cap).
- **Eval:** precision@k and recall against ground-truth rules; decoy rejection (e.g. `orders.currency`); human-labeled precision on 100 sampled rules; recall of injected bad writes when confirmed rules are used as write guards; number of rules shown per DB (reviewer burden).
- **Learn:** keys, functional dependencies, denial constraints, approximate constraints, precision@k.

### WS5 (P2). Trends

- **Now:** deterministic `compute_trends`.
- **Read:** Cleveland et al., STL decomposition (1990) **T**; Killick et al., PELT change-point detection (2012) **T**.
- **Decision to make:** keep it minimal and deterministic, evaluate once on planted trends, and say clearly it is not a research contribution. Do not spend LLM budget here.

### WS6 (P1). LLM gateway: security, cost, reliability

- **Now:** routing, fallback, circuit breaker, retries, structured-output repair, cost ledger. Injection defense is prompt framing only; PII masking is name/shape heuristics; analyzer calls uncached; only one tier configured.
- **Read:** Greshake et al., "Not what you've signed up for" (indirect prompt injection, 2023) **T**; Hines et al., "Spotlighting" (Microsoft, 2024) **T**; Beurer-Kellner et al., "Design patterns for securing LLM agents against prompt injections" (2025) **T**; Debenedetti et al., CaMeL (2025) **T**; Willard and Louf, constrained decoding (Outlines, 2023) **T**; Chen et al., FrugalGPT (2023) **T**; Ong et al., RouteLLM (2024) **T**; Zeighami et al., BARGAIN (Berkeley EPIC) **V** (listed on the EPIC site; find the paper). Tool: Microsoft Presidio for PII detection (docs, not a paper).
- **Questions:** which structural defenses (no tools for the analyzer model, strict typed output, treat model output as untrusted data, delimiter/encoding defenses) hold up against the planted `injection_strings`? How much sensitive data reaches the model under `masked_pii`? What is the cost and latency saved by caching and parallelism?
- **Candidate upgrades:** value-pattern PII detection in addition to name heuristics; strict allow-listed output fields; cache and bounded concurrency; documented tier policy.
- **Eval:** attack-success rate over an injection suite; PII leakage rate on labeled columns; cost/latency before and after.
- **Learn:** direct vs indirect prompt injection, why "treat the model as untrusted" is the robust principle, structured outputs.

### WS7 (P1). Tool generation and MCP

- **Now:** template-based tools (`entity_list`, `entity_lookup`, `entity_search`, `status_update`, `anomaly_watch`), parameterized `:name` SQL, knowledge-map view (non-rejected items, confirmed rules only), PII columns excluded, per-call audit log, post-call webhooks.
- **Scope note:** tool choosing is out of product scope. A tiny agent harness is used only as a measurement instrument, not shipped as a feature.
- **Read:** Gao et al., "Text-to-SQL empowered by LLMs: a benchmark evaluation" (VLDB 2024, DAIL-SQL) **T** and Pourreza and Rafiei, DIN-SQL (NeurIPS 2023) **T** (to explain why constrained templates beat free-form SQL for safety); BIRD and Spider 2.0 **T**; Yao et al., ReAct **T**; Patil et al., Gorilla **T**; Yao et al., tau-bench (agent, policy and database state) **T**; the MCP specification and security-threat analyses of MCP (e.g. Hou et al. 2025) **T**; Anthropic engineering guidance on writing tools for agents **T**; OWASP Top 10 for LLM applications (excessive agency).
- **Questions:** what does the knowledge map add to tool quality? Do tool descriptions and parameter enums derived from the map improve agent success? Do rule-derived constraints (allowed values, ranges) in the parameter schema prevent invalid writes?
- **Candidate upgrades:** generate descriptions from table/column meanings; turn confirmed rules into JSON-schema parameter constraints; static SQL lint with `sqlglot` (read/write class, parameterization, no multi-statement); dry-run write tools on the practice copy before publish.
- **Eval (ablation):** same agent and tasks over the Store DB with (A) schema only, (B) plus map descriptions, (C) plus rule-derived constraints. Measure task success, wrong or invalid writes, invalid-parameter rejection, tokens, latency. Also SQL-lint pass rate.
- **Learn:** what MCP is, JSON Schema for parameters, SQL injection and parameterization, SQL ASTs.

### WS8 (P1/P2). Safe execution: practice runs, approvals, undo, durability

- **Now:** engine with durable runs, practice database copies, policy, chaos tests, audit and cost tracking.
- **Read:** Garcia-Molina and Salem, "Sagas" (SIGMOD 1987) **T**; Helland, "Life beyond distributed transactions" (CIDR 2007) **T**; idempotency keys and the transactional outbox pattern (engineering docs); durable-execution documentation (e.g. Temporal); fault-injection testing in the Jepsen style; webhook delivery practice (at-least-once plus idempotency plus HMAC signing); tau-bench for policy adherence **T**.
- **Questions:** at which step boundaries can a crash cause a lost run or a duplicate side effect? Does undo restore exact prior state for every write tool?
- **Candidate upgrades:** idempotency key per step; transactional outbox for webhooks; undo as compensating action with pre-image capture; property-based tests (Hypothesis).
- **Eval:** fault-injection matrix (crash at each boundary x N runs); invariants: lost runs, duplicate effects, undo fidelity; overhead of the safety features.
- **Learn:** ACID and isolation levels, idempotency, sagas and compensation, at-least-once vs exactly-once.

### WS9 (P0/P1). Integration: does the better map give better tools?

- Run v0 vs v1 end to end: knowledge map, then generated tools, then agent task success and invalid-write rate. One cost table, one results table, one reproduction command (`make eval`).
- This is the central claim of the work. Every earlier WS feeds it.

### WS10 (P0). Application and portfolio artifacts

- 4-6 page technical report (problem, related work from the paper notes, method, evaluation, limitations, future work).
- README with architecture diagram, reproduction steps, and a results summary.
- ADR index plus the traceability matrix as the "research appendix."
- Short email to the PI once WS2 (and ideally WS3) have first numbers; resume and statement of purpose updated with true bullets only.

---

## 5. Schedule (flexible, quality over speed)

| Days | Work | Output |
|---|---|---|
| 1-2 | WS0 | Live end-to-end run, baseline tag, eval runner, splits |
| 3-4 | WS2 | Relationship results (3 variants) |
| 5-6 | WS3 | Meanings results (payload ablation, ColSQL eval) |
| 7 | WS10 draft | Report v0 with the first two results; send email to PI if numbers are real |
| 8-11 | WS4 | Rule mining upgrades and results |
| 12-14 | WS6 + WS1 | Security and sampling results |
| 15-18 | WS7 + WS9 | Tool ablation, the end-to-end claim |
| 19-21 | WS8 | Fault-injection results |
| 22-24 | WS10 final | Final report, README, application polish |

The application goes out when WS0, WS2, and WS3 have real numbers and the report draft is honest. Later results go in a follow-up note. Confirm the actual deadline first and compress if needed.

---

## 6. Learning track and handoff format

**Principle:** Claude reads the papers, but you must be able to explain and defend every decision. Nothing counts as done until you can answer the defense questions.

**Per-WS primer** (written before coding): the concept in plain language, a small worked example on a table or two from your own databases, the 3-5 terms you must know, and "common misconceptions."

**Handoff template** (`docs/research/handoff/WSx.md`):
1. What changed (files, flags, versions).
2. Why (papers used, with one-line claims each) and what alternatives were rejected.
3. Results: baseline vs new, with confidence intervals, and one honest limitation.
4. "Explain it in 2 minutes" script.
5. Five likely reviewer questions with model answers.
6. Three quiz questions for the owner (answers hidden until the owner replies).
7. "I can't yet explain" checklist for the owner to fill in.

**Weekly rhythm:**
- Twice a week: 30-minute mock viva (Claude plays a skeptical database researcher and asks about your ADRs and results; you answer in your own words; Claude corrects).
- Weekly: re-derive one result by hand on a toy table (for example, compute an inclusion dependency or a FASTDC-style score yourself).
- Concept order for studying: relational model and keys, then dependencies and constraints, then evaluation metrics and bootstrap, then text-to-SQL, then LLM security, then transactions and idempotency.

---

## 7. Traceability matrix (maintain as you go)

| Component | Current technique | Literature | Decision | Evidence | Status |
|---|---|---|---|---|---|
| Profiling | Bounded SQL, Bernoulli sample | Abedjan 2015; Haas 1995; Charikar 2000; HyperLogLog 2007 | Fixed (ADR-015, owner-approved 2026-12-08): a `unique` rule mined from a sampled table is now marked `evidence.approximate=True`, `soft=True`, confidence halved - never silently a hard, full-scan-equivalent guarantee. Fixed (ADR-016, 2026-12-08): `pg_stats.n_distinct` is now the primary distinct-count estimator on a fresh, approximate table (raw sampled `COUNT(DISTINCT)` kept only as the fallback), with `distinct_count_source` on `ColumnProfile` recording which one actually ran; naive inverse-sample-fraction scaling was considered and rejected (measured actively worse than doing nothing on a low-cardinality shape) | Forced-sampling baseline on a planted 20,000-row table (10% Bernoulli, `tests/evals/reports/ws1-sampling.json`): raw sampled `COUNT(DISTINCT)` 1,926 vs. true 18,000 (89.3% relative error, unscaled); `pg_stats.n_distinct` matched exactly (0% error) on this data; a single planted duplicate pair was caught by a full scan on every run but missed by a 10%-sample `unique` check in 30/30 trials (100% false-"unique" rate, consistent with the analytic p^2=1% catch probability); re-run post-fix confirms the same rule is now correctly flagged `approximate`/`soft` instead of silently `False`. ADR-016 extra measurement, same table, two more planted shapes: low-cardinality (5 true distinct) and skewed/one-dominant-value-plus-singleton-tail (2,001 true distinct) - `pg_stats.n_distinct` matched exactly (0% error) on both; raw sampled matched exactly on low-cardinality but was ~90.2-90.6% off on skewed; real end-to-end run of the actual `profile_table` path (not a fabricated result) confirmed `distinct_count_source="pg_stats"` on all three columns, which required a narrow, column-restricted addition to `core/db_gateway/validator.py`'s system-schema block (previously unconditionally rejected `pg_stats`/`pg_stat_user_tables`) | Baseline measurement complete; the approximate-unique-rule gap found while measuring it is fixed and re-verified (ADR-015). The distinct-count-estimation question is now also fixed and re-verified (ADR-016) - see `docs/research/handoff/WS1.md` sections 8-9. Honestly flagged as still thin evidence for a genuinely large table (all three planted shapes fit inside `ANALYZE`'s own default full-scan sample size); the next real test-database run should check that regime |
| Relationships | Name + overlap threshold | Rostin 2009; Zhang 2010; Auto-BI 2023; Bauckmann (SPIDER); Papenbrock 2015 (BINDER) | Keep current formula, fix 3 measured defects (view exclusion, suffix name match, support-floor exception at overlap=1.0) - ADR-014 | Pagila (dev) precision 0.82->0.83 [0.71,0.93], recall 0.89->0.97 [0.92,1.0], F1 0.85->0.90; Chinook (test) precision 1.0 [1.0,1.0], recall 0.82 [0.55,1.0], F1 0.90, 0 false positives; airlines (test) precision 1.0 [1.0,1.0], recall 0.57 [0.14,0.86], F1 0.73, 0 false positives, 3 misses all a documented naming-pattern scope limit (not a defect) | Closed out on all 3 target databases (Pagila dev, Chinook test, airlines test). Running the airlines eval surfaced and fixed 2 previously-latent production bugs (empty row-estimates meant TABLESAMPLE never actually fired; an invalid alias/TABLESAMPLE ordering once it did) - both regression-tested |
| Meanings | One LLM call per table | ColSQL; Sherlock/Sato; BIRD | Decided (ADR-017, 2026-12-08): keep V2 (samples) as the default - Part A's evidence against it is a terse-reference metric artifact, not a real quality regression, and no evidence supports V3/V4; separately, diagnosed and fixed the `StructuredOutputFailed` reliability confound (gpt-5-mini is a reasoning model, hidden reasoning tokens competed with the visible SQL JSON for `text_to_sql_eval.py`'s too-tight `max_output_tokens=400`, and the gateway's repair-retry never raises that budget so it couldn't recover) - raised to 1200, regression-tested, scoped to the eval harness only | Baseline (BIRD mini_dev `superhero`, real model, $0.046, 3 infra bugs found+fixed). Payload ablation (3 tables x 5 variants `names_only`->`neighbors`, $0.037/15 calls): token-overlap-F1 vs. BIRD's own `database_description` CSVs (explicit ColSQL gold-set substitute, not validated equivalent) *decreases* as richness increases for 2 of 3 tables - traced to richer variants writing longer, more specific text that a terse-reference overlap metric penalizes, not to worse content. Downstream check (all 52 BIRD mini_dev `superhero` questions, one-shot text-to-SQL execution accuracy, $0.077/149 calls): raw accuracy WITH descriptions 42.3% [28.8%,55.8%] vs. WITHOUT 53.8% [40.4%,67.3%] - opposite direction from ColSQL's own finding, but dominated by a structured-output/gateway failure-rate confound (50% vs. 36.5% of calls failed before producing a query); conditional on a query being produced, accuracy is statistically flat (84.6% vs. 84.8%, overlapping CIs). No new real spend for the reliability diagnosis - traced to code already in the repo (`_openai_shared.py`'s health-check comment documents the same reasoning-token behavior for this model family) | Baseline, payload ablation and downstream check all closed; ADR-017 makes the keep-V2-default call and fixes the measured reliability confound (`tools/kb_eval/text_to_sql_eval.py`'s `SQL_MAX_OUTPUT_TOKENS`, `tests/unit/tools/test_text_to_sql_eval_tokens.py`) - see `docs/research/handoff/WS3.md` sections 8-11 and `docs/adr/ADR-017-ws3-meanings-payload-and-reliability.md`. A clean (post-fix) repeat of the downstream check is a deliberate future follow-up, not done here |
| Rules | Seven miners (`status_transition` shapes (a) and (b)) + LLM explanation | FASTDC; DCFINDER; Livshits 2020; Rapidash; TANE; HyFD; Deequ; Auto-Validate; SPADE; CHAT2RULES (UNVERIFIED, patent-only) | `status_transition` shape (b): build it (owner-delegated, 2026-12-08) - done. Part C item 1 (100-rule sample): owner decided (2026-12-08) to have Claude do LLM-as-judge labeling instead of doing it personally - done, explicitly NOT human-validated. Part C item 2 (write-guard recall): the real enforcement already existed (`core/policy/rule_checks.py` via `core/engine/dbcontext.py`) - measured it directly, done. Ranking signal (general), LLM-as-filter (general): still TBD/open | Shape (b) built, unit-tested (8 tests), wired into the real pipeline and the eval harness; 0 real-database examples in the Store/dev-test fixtures to measure recall against (checked, not assumed - see `docs/research/handoff/WS4.md`). Deterministic ranking-signal comparison on the Store (65 mined rules, 5 ground-truth matches): support best-orders matches on this one run (precision@5 0.40, rank of first match 1) vs succinctness/coverage/violation-rate (precision@5 0.20, rank 1/1/3) - one database, one scale, not a general claim. **LLM-judge 100-rule sample** (`docs/research/results/ws4-llm-judge-labels.json`, NOT human-validated): 100 real rules sampled from 377 already-mined across 5 real connections (Pagila, Chinook, two Store/ecommerce connections, Store row-level-test), labeled by Claude applying a stated, inspectable rubric (table/columns/params/support/violation_rate/confidence only) - 74 meaningful, 13 not_meaningful, 13 unsure, real spend $0.00 (no separate `core/llm_gateway` call made - Claude did the judging directly, see `docs/research/handoff/WS4.md` section 8). Ranking-signal comparison against these labels (`tests/evals/reports/ws4-llm-judge-ranking.json`): support/succinctness tie best at precision@5 0.80, coverage worst (0.00) due to a real artifact (some `column_comparison` rules' cross-table support exceeds the single-table row count used as coverage's denominator). **Write-guard recall** (`tests/evals/reports/ws4-write-guard-recall.json`, real engine `propose_write`/`apply_write` against a real Postgres, two confirmed hard rules - `not_null`, `range` - plus one confirmed soft rule - `column_comparison` - genuinely mined and confirmed, not hand-built): 15/15 injected bad writes caught (recall 1.0: 10/10 hard-rule violations hard-blocked at both `propose_write` and `apply_write`, 5/5 soft-rule violations correctly flagged for approval rather than hard-blocked), 0/15 valid control writes wrongly blocked (false-positive rate 0.0). Found and fixed a real, separate defense-in-depth gap while building this: `PostgresConnector.preview_write`/`apply_write`'s `rule_checker` parameter defaulted to `None`, so a direct caller bypassing `core/engine/dbcontext.py` could silently skip confirmed-rule checking; the default is removed (fail closed, not replaced with a sentinel) | Implemented (Parts A+B of the owner-delegated scope, plus Part C items 1 and 2, see WS4-rules.md's Scope note and WS4.md sections 8-9). This closes WS4 Part C entirely. Ranking signal (general) and LLM-as-filter (general) remain open, unchanged |
| Trends | Deterministic | STL (Cleveland 1990); PELT (Killick 2012) | Keep minimal, per plan's own decision | Primer + 2 verified papers written; planted +50% month-over-month growth, exactly reproduced by `compute_trends` against a real Postgres (`tests/evals/reports/ws5-trends.json`) | Closed. The single planted-trend check the plan specifies is done, passing; no further WS5 work planned (see `docs/research/handoff/WS5.md`) |
| LLM gateway | Prompt framing, retries, cost ledger | Greshake 2023; Hines 2024 (Spotlighting); Beurer-Kellner 2025; CaMeL 2025; Outlines 2023; FrugalGPT 2023; RouteLLM 2024; BARGAIN 2025 | Items 1-2 owner-delegated (done). Item 3 unblocked 2026-12-09 (second real tier, `luna`, provisioned and verified live) and measured: keep single-tier (`mid`-only) routing for `infer_table_meanings` - do not adopt the measured small-first cascade as implemented (ADR-018, 2026-12-10). Also found and fixed, same baseline run: `SqlRouteSource.provider()` was letting a candidate's build failure (missing secret) crash the whole `gateway.generate()` call instead of falling back to the tier's next candidate | Two real runs against the Datapilot Store's planted attack suite, $0.01409425 total (4 real `azure_openai/gpt-5-mini` calls): first run found `SAMPLE_VALUE_TRUNCATE_CHARS=40` truncates most planted strings' payload before either prompt sees it; same-day follow-up planted 3 new <=40-char strings (`tools/kb_eval/_ws6_plant_short_strings.py`) - one reached the model fully intact (38 chars) and still showed 0% attack success under both the current prompt and the Spotlighting-datamark variant (`core/analyzer/prompts/kb_meanings.v2-datamark.md`), the first genuinely fair test run; also found a second, independent limitation (`SELECT DISTINCT ... LIMIT 5` with no `ORDER BY` doesn't reliably surface every planted value). PII-leakage comparison (`is_pii_like` vs. `is_pii_like_v2`) still shows no live difference on this Store, same truncation reason, mechanism demonstrated separately in `tests/unit/analyzer/test_masking.py`. **Item 3 baseline** (`tools/kb_eval/cost_routing_eval.py`, real spend $0.0126, 5 Store tables): `small` (`gpt-6-luna`) ran 40-55% faster and used ~40% of `mid`'s output tokens on every table, but its self-reported confidence was uniformly 0.96-0.98 (never near the 0.6 escalation threshold) while token-overlap F1 against `mid`'s output was only 0.31-0.47 - the cheap escalation check never fires regardless of how much the output actually diverges, so it provides no real quality floor. `small` (`gpt-6-luna`) had no `model_prices` row at baseline-run time (dollar comparison incomplete, token counts real); a real price (verified against OpenAI's official docs, Azure parity assumed) was added 2026-12-10, completing the dollar comparison from the already-recorded tokens: `small` $0.00179 vs. `mid` $0.01263 for the same 5 tables, an ~86% dollar reduction, consistent with the token-count savings | See `docs/research/handoff/WS6.md` and `docs/adr/ADR-018-ws6-cost-routing.md`. One intact-trial result (0/2) so far on items 1-2 - not enough to generalize about prompt framing. Item 3: baseline done (now including real dollar figures), decision made (keep single-tier), reversal criterion is a better escalation signal or an owner-labeled quality judgment on the F1 divergence - neither done here |
| Tool generation | Templates + parameterized SQL | DAIL-SQL; DIN-SQL; Spider 2.0; ReAct; Gorilla; tau-bench; Hou 2025 (MCP security); Anthropic tool-writing guidance; OWASP Excessive Agency | Keep templates (safety argument, not accuracy), add map descriptions (B) and rule-derived `enum` constraints (C) to the tool catalog shown to a model - small first-pass ablation, owner-delegated scope | Store DB (small scale), 6 tasks x 3 arms, real `gpt-5-mini`: task success A 5/6, B 5/6, C 6/6; invalid-write-let-through on the one deliberately-bad-status task: A yes, B yes, C no; SQL-lint pass rate 17/17 (100%) via real `validate_sql`/`validate_write`; real spend $0.0305 total ($0.0054 for the committed run) of $5.00 budget | Implemented. First-pass 6-task ablation done; `pass^k` repeated-trial reliability explicitly skipped (not shortcut) per the WS7 primer's owner-delegated decision; a real production gap found (`normalize_params_schema` over-required `entity_list_tool`'s optional filter params) was fixed and regression-tested same day, with one narrow, honestly-flagged behavior-change caveat for hand-written MCP tools (see `docs/research/handoff/WS7.md`) |
| Safe execution | Durable engine, practice copy | Sagas 1987; Helland 2007; transactional outbox; Temporal durability docs; Jepsen; webhook delivery practice; tau-bench | Build the fault-injection matrix as a direct extension of `tests/chaos/test_chaos.py` (owner-delegated decision, 2026-12-08); executed for real 2026-12-10 via a throwaway Linux container with the host's Docker socket mounted in | 5 step-boundary kinds identified against the real code (claim-not-effected, effected-not-done, step-succeeded-run-not-drained, webhook-mid-delivery, undo-mid-batch); `tests/chaos/test_fault_injection_matrix.py` collects/typechecks cleanly and now passes 5/5 for real. Found and fixed a real production bug along the way: `core/undo/service.py`'s compare-and-set used raw `to_jsonb(t) = %(after)s::jsonb`, which never matches a numeric/date/UUID column (a `Decimal` is JSON-stringified before storage, Postgres's own `to_jsonb()` renders it as a bare number) - every restore attempt silently reported a false conflict and never actually restored the row; fixed with a type-aware, NULL-safe per-column comparison. Also found and fixed four test-harness-only bugs (not production): a test-only node missing a reconciler, a stale `@lru_cache`d secrets store across tests, a placeholder hostname, and a fingerprint parameter mismatch | Matrix built AND executed; 5/5 boundaries pass after the fixes above (see docs/research/handoff/WS8.md section 8). Overhead measurement (primer item 4) still not produced; the result is scoped to the five planted scenarios measured, not a general durability guarantee |
| Integration (WS9: does the better map give better tools?) | Synthesis only - no new technique, reuses WS7's own 3-arm ablation (`tools/kb_eval/ws7_tool_ablation.py`) as the reproduction command (`make eval-ws7`) | n/a (synthesis of WS2/WS3/WS4/WS7's own already-verified literature) | Report WS7's existing 3-arm result as the central claim, honestly: rule-derived constraints (arm C) measurably prevented an invalid write; map descriptions alone (arm B) showed no task-success gain over bare schema (arm A) on this suite | Cost table and results table pulled, not re-derived, from WS2/WS3/WS4/WS7's own handoff notes (total real spend across all four ~$0.19); `make eval-ws7` verified once (fake provider, $0) to run WS7's real harness end to end against the real, already-analyzed Store connection | See `docs/research/handoff/WS9.md`. First-pass synthesis of first-pass results - WS7's 6-task single-database suite, WS3's confounded downstream check, WS1's open sampling gap, and WS4's un-run write-guard check are all named as open limitations, not hidden |

---

## 8. Prompts for Claude Code

**8.1 Add to the repo's `CLAUDE.md`:**

```text
Research protocol: follow RESEARCH_PLAN.md section 2 for every change to the analyzer, builder, LLM gateway, or engine.
Never cite a paper from memory; verify via search/fetch, record URL and key claims in docs/research/papers/.
Never invent results. Report only numbers produced by commands you ran, with the command and date.
Do not tune on test databases. Respect EVAL_BUDGET_USD and cache every LLM call.
After each workstream, write the handoff note and ask me the defense questions before moving on.
```

**8.2 Kickoff prompt (paste once):**

```text
Read RESEARCH_PLAN.md and AUDIT.md in full. Do not write code yet.
Step 1: Verify the plan against the repo (file paths, flags, existing eval harness). List mismatches.
Step 2: Start WS0 only. Write its primer to docs/research/primers/WS0-foundation.md, then ask me 3 questions and wait.
Step 3: After I answer, run the full analysis workflow end to end on a live Postgres, fix blockers, tag baseline-v0, and build the generic eval runner with dev/test splits, bootstrap CIs, and the budget guard.
Follow section 2 of the plan strictly. Ask before spending any LLM budget. At the end, write the WS0 handoff note and quiz me.
```

**8.3 Per-workstream prompt (replace X):**

```text
Start WSX from RESEARCH_PLAN.md. Follow the research-first loop in section 2.
1) Write the primer and quiz me first.
2) Read every listed source via search/fetch and write paper notes; flag anything you cannot verify and find substitutes if needed.
3) Run the baseline on the dev split and save results.
4) Write the ADR comparing the candidate approaches with evidence, then wait for my approval before implementing.
5) Implement behind a flag, evaluate on dev, then once on test with confidence intervals.
6) Write the handoff note, update the traceability matrix, and run the defense check.
Do not skip steps or merge them.
```