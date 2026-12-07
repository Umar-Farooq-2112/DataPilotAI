---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation and applicability of Sato's contextual semantic column typing.
---
# Zhang et al. - "Sato: Contextual Semantic Type Detection in Tables"

**Citation:** Dan Zhang, Yoshihiko Suhara, Jinfeng Li, Madelon Hulsebos, Cagatay Demiralp,
Wang-Chiew Tan. "Sato: Contextual Semantic Type Detection in Tables." Proceedings of the VLDB
Endowment, VLDB 2020.

**Verification:** `VERIFIED`. Confirmed via arXiv (arxiv.org/abs/1911.06311), the Megagon Labs
project page, and a UMass research-group post announcing the VLDB 2020 acceptance. Author list
(overlapping with Sherlock's Hulsebos) and venue consistent across sources.

**Method summary:** Extends Sherlock's per-column deep model with table-level context - topic
modeling over the whole table plus structured prediction across all of a table's columns jointly,
so an ambiguous column (e.g. a bare number column) can be disambiguated using its table's other
columns (e.g. a table that's clearly about flights makes "duration" more likely than "age").

**What it claims:** Column semantic typing improves when columns are predicted jointly with their
table's context, not independently - the same "local vs. global" theme as WS2's Auto-BI note, here
applied to typing instead of relationship discovery.

**What its evaluation shows:** Support-weighted F1 0.925, macro F1 0.735 (macro is lower - rarer
types are harder, a useful caveat not to flatten away), exceeding prior state of the art including
Sherlock's single-column approach.

**Limits:** Like Sherlock, a trained model requiring the VizNet-scale corpus to reproduce from
scratch; Datapilot's use is almost certainly as evidence for the *value* of table-level context,
not as a model to retrain and deploy.

**Applies to Datapilot because:** `core/analyzer/meanings.py`'s current payload is per-table (one
LLM call per table), already somewhat contextual, but the plan's WS3 payload-ablation question
("neighbor tables" as an additional signal) is directly Sato's finding generalized one level up -
evidence that cross-table context, not just cross-column, may help meanings quality too.
