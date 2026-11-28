---
status: approved
owner: product
last_reviewed: 2026-11-28
purpose: One-page vision, audience and positioning for Datapilot AI.
---
# Vision

**Datapilot AI is the safe agent layer between AI and your SQL database.** Connect a database;
the platform learns it, then helps you build agents, MCP tools and workflows on top, tests them
safely, and runs them durably. Use it from your own app (MCP URL, API) or build workflows
visually — like n8n, but built for databases.

## What it does (v1)
1. **Connect** a PostgreSQL database with separate read and write logins.
2. **Understand it.** The platform builds a knowledge map: what each table and column means,
   how tables relate, which business rules hold in the data (status flows, value limits,
   uniqueness) and basic trends. The user confirms, edits or rejects the rules.
3. **Suggest and build.** From the knowledge map it proposes agents, MCP tools and workflows,
   or builds one from a plain-English request. The result is a workflow of simple, safe nodes.
4. **Test.** Run it on a copy of the database and see exactly what would happen.
5. **Run.** Schedule it or run it manually; expose MCP tools to Claude, Cursor or a chatbot.
6. **Stay in control.** Confirmed rules act as guardrails, risky writes wait for approval,
   every change can be undone, every run shows its cost.

## Who it is for
- **App developers** who want AI features (a chatbot, automations) on their existing database
  without building agent infrastructure.
- **Operations teams** who want agents working on business data without asking engineers for
  every change.
Typical company: 10–500 people running on a SQL database (e-commerce, SaaS, marketplaces,
bookings, logistics).

## Problems it solves
Building a reliable agent on a database takes months · teams don't know what is worth
automating · fear of AI changing real data · unpredictable AI cost · agents are hard to debug.

## Positioning
Not a general automation tool (n8n has hundreds of integrations) and not a one-off analysis
assistant. Datapilot is **agent infrastructure for databases**: durable execution, a database
gateway, a policy engine and a multi-provider LLM gateway, with a visual builder as one way in.

## Non-goals (v1)
MySQL and other engines · warehouses and NoSQL · replacing BI dashboards · training models ·
schema changes by agents (agents never create, alter or drop tables) · Slack/Teams assistants ·
multi-user teams and roles · cloud deployment.

## Success looks like
A demo on a sample store database where you connect, see the knowledge map and rules, build an
agent from a suggestion, practice-run it, launch it, approve a write and undo it, with the cost
of every step visible, and a chaos test showing zero lost runs and zero duplicate actions.
