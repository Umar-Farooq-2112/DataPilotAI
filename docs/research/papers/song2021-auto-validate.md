---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS4 - verified citation for Auto-Validate, unsupervised pattern-based validation rules.
---
# Song, He - "Auto-Validate: Unsupervised Data Validation Using Data-Domain Patterns Inferred from Data Lakes"

**Citation:** Jie Song, Yeye He. SIGMOD 2021. arXiv:2104.04659.

**Verification:** `VERIFIED` via the official Microsoft Research publication page
(microsoft.com/en-us/research/publication/auto-validate-...) and arXiv (arxiv.org/abs/2104.04659).

**Method summary:** Infers regex-like string-value patterns for a column by comparing it against
many *other* columns across a large data lake with the same semantic domain (e.g. all "zip code"
columns anywhere in the lake), rather than deriving a pattern from one column's own data alone -
a corpus-driven approach to "what does a valid value in this domain look like."

**What it claims/shows:** Substantially more effective at catching real validation failures than
prior per-column-only pattern-inference methods, validated on production data-lake data; shipped
as part of Microsoft Azure Purview's Auto-Tag feature.

**Applies to Datapilot because:** `candidates_allowed_values` and the `range`/`not_null` miners
infer validation patterns from one table's own profile only, with no cross-tenant/cross-table
corpus to compare against - this paper is a concrete example of a stronger signal (corpus-level
pattern consensus) that's out of scope for a single-tenant SQL database today but worth naming as
a reason not to expect e.g. an allowed-values rule's quality ceiling to match a data-lake-scale
system's.
