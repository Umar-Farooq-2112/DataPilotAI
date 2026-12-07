---
status: approved
owner: research
last_reviewed: 2026-12-08
purpose: Paper note for WS6 - verified citation for RouteLLM, learned routing between model tiers.
---
# Ong et al. - "RouteLLM: Learning to Route LLMs with Preference Data"

**Citation:** Isaac Ong et al. (UC Berkeley, Anyscale, and others). ICLR 2025 (initial preprint
2024). arXiv:2406.18665.

**Verification:** `VERIFIED` via arXiv (arxiv.org/abs/2406.18665), the official project page
(sky.cs.berkeley.edu/project/routellm), and the LMSYS blog announcement
(lmsys.org/blog/2024-07-01-routellm).

**Method summary:** Trains a lightweight router from human preference data (which of two model
responses a person preferred) to predict, per-query, whether a cheap ("weak") model will likely
satisfy a target quality bar or whether the query needs the expensive ("strong") model - unlike
FrugalGPT's sequential cascade, each query is routed to exactly one model up front, avoiding the
latency cost of calling a cheap model first and discarding its answer.

**What it claims/shows:** Reduces cost by more than 2x (and the authors report cases of 50x+ when
routing simple queries away from a very expensive model) while holding response quality near a
target percentage of the strong model's quality.

**Applies to Datapilot because:** it's the second, complementary data point alongside FrugalGPT for
WS6's "only one tier configured" question - RouteLLM's single-shot-routing design avoids the extra
latency a cascade adds, which matters more for Datapilot's per-table analyzer calls (each already
synchronous within a durable engine step) than for a chat-style interactive application; useful to
compare which routing shape (cascade vs. single-shot classifier) fits the engine's existing
step/retry model better before picking one.
