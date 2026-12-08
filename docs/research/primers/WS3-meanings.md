---
status: draft
owner: research
last_reviewed: 2026-12-08
purpose: Plain-language primer on WS3 (table/column meanings) before any WS3 code is written.
---
# WS3 primer: table and column meanings

## Why this workstream exists
`core/analyzer/meanings.py` makes one LLM call per table (batched above 60 columns), sending
per-column stats and samples, asking for a description, role, semantic type, and PII flag - with
no cache, no temperature/reasoning-effort setting, and no way to tell whether the generated text
is actually useful versus just plausible-sounding filler. WS3 measures that, rather than assuming
more LLM output is automatically better.

## The three ideas you need

**1. Schema linking and why descriptions might matter.**
Text-to-SQL systems (and any agent translating a natural-language request into a query) have to
first figure out which tables/columns a question is even about - this step is called schema
linking. A column named `t_id_3` with no description is much harder to link correctly than one
labeled "the awarding institution's unique id." Spider (2018) and BIRD (2023) are the standard
benchmarks for measuring this end to end; ColSQL (2024) isolates the specific question "do
generated column descriptions improve that downstream accuracy," which is closer to what WS3 asks.

**2. Semantic column typing is a separate, more specific skill than general description-writing.**
"This column is an email address" is a narrower, more checkable claim than "this column stores
contact information for follow-up." Sherlock (2019) and Sato (2020) show semantic typing is
learnable from value content, not just the column name, and that *table context* improves it
(Sato over Sherlock). Korini/Bizer (2023) and ArcheType (2023) show an LLM can do this
zero-shot, with prompt design and context-sampling choices meaningfully affecting accuracy -
not a "any prompt works" result.

**3. LLM-as-judge needs its own validation.**
If you want to score 200 generated descriptions without hand-labeling all 200 yourself, it's
tempting to ask another LLM to grade them. Shankar et al. (2024) show this just moves the trust
problem - the judge inherits the same blind spots as what it's judging - unless the judge's
criteria are checked against real human judgments first. The plan's own rule ("LLM-as-judge may
supplement but must be checked against human labels") exists specifically because of this paper.

## What WS3 actually delivers
1. A payload ablation: does description quality (vs. ColSQL's gold descriptions) improve as you
   add signals - names only, then stats, then samples, then relationships, then neighbor tables?
   Which signals matter, and where are the diminishing returns?
2. A downstream check: does adding generated descriptions to a BIRD subset's schema actually
   improve text-to-SQL execution accuracy with the same model, not just look more complete to a
   human reader?
3. Semantic-type/PII accuracy measured against labeled columns, as its own metric distinct from
   description quality - these are different skills (typing vs. describing) per idea 2 above.
4. An explicit "can the model abstain" check: does forcing an answer on an opaque, uninformative
   column (e.g. a bare surrogate key) produce confident-sounding nonsense, and would allowing
   "unknown" be better?
5. Any LLM-judge score used along the way validated against an owner-labeled blind sample first
   (idea 3) - never substituted for it.

## Common misconceptions
- "More context in the prompt always helps." ColSQL's own finding cuts both ways here - more
  metadata helped even when a human judged it "superfluous," but that doesn't mean every signal
  helps every model size equally (ColSQL found the effect was most pronounced on *larger* models) -
  the payload ablation has to check this per-tier, not assume one answer for all models.
- "Semantic typing and description quality are the same problem measured two ways." They aren't -
  a column can have an excellent, specific semantic type match ("email") and a poor, generic
  description, or vice versa. Score them separately.
- "An LLM judge agreeing with itself across runs means it's a good judge." Self-consistency is not
  the same as alignment with human preference - that's exactly Shankar et al.'s point.

## Scope note (before any implementation)
This workstream's "downstream text-to-SQL" eval needs BIRD-subset data and ColSQL's gold
descriptions, and the payload-ablation step means multiple real LLM calls per table per variant,
a real-budget decision each time (as WS0's `EVAL_BUDGET_USD`/provider guard already enforce). Both
were owner-level decisions (how large a BIRD subset, what budget) - resolved 2026-12-08: BIRD's
own "mini_dev" subset (11 real databases, officially curated by the BIRD team, PostgreSQL-native)
and a $5 eval budget. See `docs/research/handoff/WS3.md` for the first real baseline run
this unlocked - a correctness check of the *current* system on real data, not yet the payload
ablation or the ColSQL/downstream-accuracy comparison, which remain separate, larger next steps.
