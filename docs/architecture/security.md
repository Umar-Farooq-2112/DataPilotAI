---
status: approved
owner: architecture
last_reviewed: 2026-11-30
purpose: Credentials, roles, guardrail layers and data handling rules for v1.
---
# Security and guardrails

Principle: **the AI proposes, code decides.** No model output touches data without passing
code-enforced checks, and every check **fails closed**.

## Credentials and roles
- Database passwords and API keys live in the secrets store (v1: local encrypted file behind a
  `SecretsStore` interface; AWS Secrets Manager in v2). Tables hold references only.
- Each connection has a **read login** (used for analysis, reads, MCP reads) and an optional
  **write login** (used only by the DB gateway's write path). On connect the gateway verifies the
  read login cannot write (SPEC-005 R4; see `docs/runbooks/connect-a-database.md` for the exact
  checks and how to create safe roles). Before connecting, the gateway also validates the host
  against blocked network ranges (link-local, cloud metadata, and private ranges in `prod`) and
  connects to the pre-validated address so DNS cannot change it afterward (R3).
- **Shared SSRF guard** (`core/common/netguard.py`, SPEC-010 R3): the same host-validation rules
  above, factored out of the Postgres connector so the `webhook` notification channel reuses them
  rather than reimplementing them. A webhook send resolves the URL's host, validates every
  returned address the same way, then pins the actual HTTP request to that one validated IP
  (original hostname kept only for the `Host` header and TLS SNI) — the same DNS-rebinding
  protection the DB connector has, applied to outbound webhook calls.
- Secrets never appear in prompts, logs, error messages or test fixtures.

## Guardrail layers (v1)
| # | Layer | Enforced by |
| --- | --- | --- |
| 1 | Identity and rate limits (single admin in v1; MCP access tokens: `dp_mcp_<token>` bearer, sha256-hashed, constant-time compared, per-endpoint Redis token bucket plus a concurrency cap, SPEC-013 R5/R8) | api, mcp |
| 2 | **Query safety:** every SQL statement is parsed (sqlglot) and checked against an allow-list: a single statement, expected type only, known tables, no dangerous functions (file access, sleep, advisory locks), bound parameters only, `LIMIT` enforced, statement timeout, `EXPLAIN` cost cap. Implemented by `core/db_gateway/validator.py` (SPEC-005); rules, rejection codes and the execution limits are documented in `docs/architecture/db-gateway.md`. | db_gateway |
| 3 | **Write safety:** `UPDATE` and `INSERT` only (`DELETE` and DDL blocked in v1); preview in an uncommitted transaction; affected-row limits; confirmed rules checked against the after-state; approval policy; apply exactly once even across a crash (`pg_xact_status` reconciliation, ADR-011 — an unresolvable state fails closed, never repeats the write); undo is compare-and-set, never forced (ADR-008) | db_gateway, policy, undo |
| 4 | **Action safety:** only allow-listed nodes and tools per agent; idempotency keys; approval above thresholds | engine, policy |
| 5 | **Output safety:** secrets and masked columns never returned; MCP tools scoped to chosen tables (R6: `allowed_tables` restricted to the endpoint's own tables before validation, never the connection's full schema; PII and secret-named columns excluded from generated tool output by default, SPEC-013 R3) | channels, db_gateway |

## Untrusted data
Text read from a customer database (reviews, notes, names) is **data, never instructions**.
It is passed to models only as clearly delimited data, and tool calls that follow from it
face the same policy checks as any other. A prompt-injection test set runs in CI (see
`tests/evals/`).

## Data minimization
- The analyzer stores statistics and small samples, not tables.
- Values sent to a model for meaning inference are limited to statistics and a few **masked**
  samples per column (default: values are masked if the column looks like personal data: emails,
  phones, names, addresses, ids). Behavior is configurable per connection.
- LLM prompts and responses are logged only when `LOG_LLM_CONTENT=true`, and are redacted first.
- **Practicing an agent copies a bounded sample of the customer's data** (the tables its workflow
  needs, up to `PRACTICE_MAX_ROWS_PER_TABLE`/`PRACTICE_MAX_ROWS_TOTAL` rows) onto a
  platform-controlled practice server (`PRACTICE_ADMIN_URL`, ADR-007) for the duration of the run,
  through the read login only — the write login's secret is never loaded for a practice copy. The
  scratch database is dropped once the run finishes (or by the TTL reaper if it crashes); no
  customer data from a practice run is retained beyond that. Anonymization of copied data beyond
  the row-limit/subset policy is out of scope for v1 (SPEC-012).

## Audit
Every query, write, approval, undo and configuration change writes an `audit_log` row (who,
what, when, subject). Exportable in v2.
