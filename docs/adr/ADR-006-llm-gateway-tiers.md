---
status: approved
owner: core/llm_gateway
last_reviewed: 2026-11-28
purpose: Record the decision that all model calls go through one gateway and code asks for tiers.
---
# ADR-006: One LLM gateway; code asks for tiers, never models

**Status:** accepted · **Date:** 2026-11-28

## Context
The product must work with many providers (OpenAI, Azure OpenAI, Anthropic, Gemini, OpenAI-compatible
servers, Jev) and control cost and reliability across them.

## Decision
All model calls go through `LLMGateway`. Code requests a tier (`small`, `mid`, `top`) or a decision;
routing configuration maps tiers to ordered provider and model candidates. Providers implement the
`ModelProvider` interface and only translate; the gateway owns routing, retries, fallback, caching,
budgets and the cost ledger.

## Consequences
Switching or adding providers is configuration plus one adapter file; behavior (retries, cost, logging)
is identical for all providers; model names never appear in business code. Every provider must pass
the same contract tests.

## Alternatives considered
Calling provider SDKs directly from blocks: faster at first, but duplicates retry, cost and fallback
logic and locks the product to one vendor.
