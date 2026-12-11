---
status: approved
owner: product
last_reviewed: 2026-11-28
purpose: One name per concept; use these terms in code, APIs, UI and docs.
---
# Glossary

| Term | Meaning |
| --- | --- |
| Tenant | The organization that owns everything below it (v1: one tenant) |
| Project | A workspace inside a tenant: connections, agents and runs |
| Connection | Saved access to one customer database (read login + optional write login) |
| Schema snapshot | What the analyzer saw in a database at a point in time |
| Knowledge map | Everything learned about a connection: meanings, relationships, rules, trends |
| Knowledge item | One entry in the knowledge map, with evidence and a status (`suggested`, `confirmed`, `rejected`) |
| Rule | A knowledge item of kind `rule`: a business rule that holds in the data. Confirmed rules act as guardrails |
| Trend | A knowledge item of kind `trend`: counts over time, top values, growth |
| Suggestion | A proposed agent, MCP tool or workflow derived from the knowledge map |
| Agent | A published, versioned workflow plus its triggers |
| Workflow | The JSON graph of nodes an agent runs |
| Node | One step type (`db_read`, `ai_step`, ...). In code the interface is called `Block` |
| Run | One execution of a workflow (`live` or `practice`) |
| Step | One node's execution inside a run |
| Side effect | Any action outside the platform (database write, email, webhook); always has an idempotency key |
| Approval | A pending human decision on a proposed action, with a preview of the exact rows |
| Write record | Internal `undo_log` row: before and after values of a row a write changed (no undo feature, ADR-022) |
| Practice run | A run against a database copy; never touches real data |
| Policy decision | `allow`, `approve` or `block` for a proposed action |
| Tier | A model class requested by code: `small`, `mid`, `top` (plus `decide`); routing maps tiers to providers |
| Provider | An LLM vendor adapter (OpenAI, Azure OpenAI, Anthropic, Gemini, ...) |
| Cost entry | One model call's tokens, price and dollars in the ledger |
| MCP endpoint | A scoped MCP server URL exposing tools for chosen tables |
