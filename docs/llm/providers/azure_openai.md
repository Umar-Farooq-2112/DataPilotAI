---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The azure_openai provider adapter - doc URLs, date checked, request mapping, error table, quirks.
---
# Provider: azure_openai

**Doc URLs used, date checked 2026-11-29:**
- https://learn.microsoft.com/azure/ai-services/openai/reference
- https://learn.microsoft.com/azure/foundry/openai/api-version-lifecycle

SDK: `openai` (`AsyncAzureOpenAI` client) - the same Python package as `openai`, configured
differently. Same wire format and request/response/error mapping as
[openai.md](openai.md); only the differences are documented here.

## Config
`core/llm_gateway/config.py`'s `AzureOpenAIConfig`: `endpoint` (protocol + hostname only, e.g.
`https://<resource>.openai.azure.com`, no path), `api_version` (a dated string, e.g.
`2024-10-21`, or a `-preview` suffix; confirm the current value against Azure's API-version
lifecycle doc when configuring - never hardcoded here). `api_key_ref` as usual.

## The one thing that's different: `model`
**The route's `model` is the Azure deployment name, not a base model id.** The SDK's `model=`
parameter is passed the deployment name exactly as the normalized request's `model` field - the
gateway fills it from `model_routes.model`, so the operator sets the deployment name there.

Two client shapes exist in Azure's current docs:
1. **Dated API** (what this adapter uses): `AsyncAzureOpenAI(azure_endpoint=..., api_key=...,
   api_version=...)`; the client appends `/openai/deployments/{deployment}/chat/completions
   ?api-version=...` itself.
2. **Newer v1 GA API** (opt-in, no `api_version` needed): a plain `AsyncOpenAI` client with
   `base_url="https://<resource>.openai.azure.com/openai/v1/"`. Not used here in v1 to keep one
   code path with `openai_compatible`-style `base_url` reserved for genuinely third-party servers;
   worth revisiting once this becomes the clear default.

## Error mapping and quirks
Identical to [openai.md](openai.md)'s table (same SDK, same exception classes). One Azure-specific
quirk: there is no generic "list deployments" call usable for an arbitrary health check, so
`health()` calls a placeholder deployment name and reports failure if it doesn't exist - a
known, documented limitation (the UI's "Check health" button only proves the endpoint and key are
reachable, not that a specific deployment exists; use `POST /v1/llm/test` against a real route to
confirm a deployment).

## Code and tests
Code: [core/llm_gateway/providers/azure_openai.py](../../../core/llm_gateway/providers/azure_openai.py).
Tests: [tests/llm_contract/test_azure_openai.py](../../../tests/llm_contract/test_azure_openai.py).
