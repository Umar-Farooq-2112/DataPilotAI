---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The openai provider adapter - doc URLs, date checked, request mapping, error table, quirks.
---
# Provider: openai

**Doc URLs used, date checked 2026-11-29:**
- https://developers.openai.com/api/docs/api-reference/chat/create
- https://developers.openai.com/api/docs/guides/function-calling
- https://developers.openai.com/api/docs/guides/structured-outputs
- https://developers.openai.com/api/docs/guides/error-codes
- https://developers.openai.com/api/docs/pricing

SDK: `openai` (Python). Endpoint: `POST https://api.openai.com/v1/chat/completions` via
`AsyncOpenAI().chat.completions.create(...)`.

## Config
`core/llm_gateway/config.py`'s `OpenAIConfig`: `base_url` (optional, for proxies that otherwise speak
the exact OpenAI API). The key is a plain `api_key_ref` on the `llm_providers` row (R2), not inside
`config`.

## Request mapping
| Normalized field | OpenAI field |
| --- | --- |
| `system` | prepended as a `{"role": "system", ...}` message |
| `messages[].role == "tool"` | `{"role": "tool", "content", "tool_call_id"}` |
| `messages[].role == "assistant"` with `ToolCallPart`s | `message.tool_calls: [{"id", "type": "function", "function": {"name", "arguments": <JSON string>}}]` |
| `max_output_tokens` | `max_completion_tokens` (the current field; `max_tokens` is deprecated) |
| `tools` | `tools: [{"type": "function", "function": {"name", "description", "parameters"}}]` |
| `tool_choice` | passed through as-is (`"auto"`/`"none"`/`"required"`) |
| `response_schema` (native only) | `response_format: {"type": "json_schema", "json_schema": {"name": "response", "schema": ..., "strict": true}}` |
| `stop` | `stop` (array) |

`structured_output` capability defaults to `"native"` (OpenAI supports `json_schema` response
format).

## Response mapping
`finish_reason`: `stop`→`stop`, `length`→`length`, `tool_calls`→`tool_calls`,
`function_call` (legacy)→`tool_calls`, `content_filter`→`content_filter`; overridden to
`tool_calls` whenever any tool call is present. Usage: `usage.prompt_tokens`/`completion_tokens`;
cached input from `usage.prompt_tokens_details.cached_tokens`; reasoning tokens from
`usage.completion_tokens_details.reasoning_tokens`.

## Error mapping
| OpenAI SDK exception | HTTP | Maps to |
| --- | --- | --- |
| `AuthenticationError`, `PermissionDeniedError` | 401, 403 | `AuthError` |
| `RateLimitError` | 429 | `RateLimited` (`retry_after_s` from the `Retry-After` header if present) |
| `APITimeoutError` | — | `Timeout` |
| `APIConnectionError` | — | `Unavailable` |
| `BadRequestError` with `error.code == "context_length_exceeded"` | 400 | `ContextLengthExceeded` |
| `BadRequestError` (otherwise) | 400 | `InvalidRequest` |
| `InternalServerError` | 5xx | `Unavailable` |
| any other `APIStatusError` | — | `ProviderError` |

Mapped messages are the exception's class name and HTTP status only - never the raw SDK message,
which can echo request content back.

## Quirks
- `max_tokens` is deprecated in favor of `max_output_tokens` -> `max_completion_tokens`; passing the
  old field is accepted by the API but this adapter only ever sends the current one.
- The 429 response documents a `Retry-After` **header**; an additional `retry_after` body field is
  not confirmed in the current docs, so only the header is read.
- `context_length_exceeded` as a literal `error.code` string value is corroborated by community
  reports, not shown as a literal JSON example on the current error-codes page; treated as
  authoritative here but worth re-confirming if OpenAI changes this field.
- Current model ids and prices are **not** hardcoded anywhere in code (per this spec); operators
  fill `config/llm.yaml`'s `<placeholder>` model ids from OpenAI's live model list, and
  `model_prices` rows from https://developers.openai.com/api/docs/pricing at the time a model is
  added, never copied from this doc or from training data.

## Capabilities
`generate=true`, `decide=false` (handled by the gateway as `structured_generate`),
`structured_output="native"`, `tool_calling=true`, `prompt_caching=true`. `max_context_tokens`/
`max_output_tokens` defaults are conservative placeholders (`_openai_shared.default_capabilities`);
override per route via `capabilities_override` since these vary by model and change over time.

## Code and tests
Code: [core/llm_gateway/providers/openai.py](../../../core/llm_gateway/providers/openai.py),
[core/llm_gateway/providers/_openai_shared.py](../../../core/llm_gateway/providers/_openai_shared.py).
Tests: [tests/llm_contract/test_openai.py](../../../tests/llm_contract/test_openai.py).
