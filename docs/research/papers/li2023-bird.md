---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS3 - verified citation for the BIRD text-to-SQL benchmark.
---
# Li et al. - BIRD ("Can LLM Already Serve as A Database Interface? A BIg Bench for Large-Scale Database Grounded Text-to-SQLs")

**Citation:** Jinyang Li et al. NeurIPS 2023 (Spotlight). arXiv:2305.03111.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2305.03111), the NeurIPS 2023 virtual
poster page (neurips.cc/virtual/2023/poster/73529), and bird-bench.github.io.

**Method summary:** 12,751 text-to-SQL pairs over 95 real, messy (dirty/noisy) databases, 33.4GB
total, emphasizing database *values* (not just schema) and SQL efficiency on large databases, not
only correctness.

**What it claims/shows:** Even strong models (ChatGPT-era) scored ~40% execution accuracy vs. 93%
human performance - headroom remains large, and value-grounding/dirtiness are real, underserved
difficulties, not solved by schema-only approaches.

**Applies to Datapilot because:** ColSQL (Wretblad 2024) is built on BIRD's dev set, so WS3's
downstream text-to-SQL eval inherits BIRD's databases/questions - this note exists so that
dependency is itself a verified, checkable source, not an unverified assumption.
