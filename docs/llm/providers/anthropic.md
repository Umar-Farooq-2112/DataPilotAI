---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The anthropic provider adapter - doc URLs, date checked, request mapping, error table, quirks.
---
# Provider: anthropic

**Doc URLs used, date checked 2026-11-29:**
- https://platform.claude.com/docs/en/api/messages (redirected from docs.anthropic.com/en/api/messages)

SDK: `anthropic` (`AsyncAnthropic`). Endpoint: `POST /v1/messages` via
`client.messages.create(...)`.

## Config
`core/llm_gateway/config.py`'s `AnthropicConfig`: no fields beyond the row's `api_key_ref`.

## Request mapping
Anthropic has only `user`/`assistant` message roles (no `system` or `tool` role in `messages`):
- `system` (top-level field) and any normalized `Message` with `role == "system"` are folded into
  one top-level `system` string, joined with newlines.
- A normalized `role == "tool"` message (a `ToolResultPart`) becomes a `user`-role turn containing
  a `{"type": "tool_result", "tool_use_id", "content", "is_error"}` block - Anthropic represents
  tool results as a block within a user turn, not a separate role.
- `max_output_tokens` → `max_tokens` (required by the API, unlike OpenAI). `stop` → `stop_sequences`.
- `tools` → `[{"name", "description", "input_schema"}]`; `tool_choice`:
  `"auto"`→`{"type":"auto"}`, `"none"`→`{"type":"none"}`, `"required"`→`{"type":"any"}` (Anthropic
  has no `"required"` word; `"any"` is its equivalent - "use any available tool").
- `response_schema` is **never** sent to Anthropic: as of the date checked, Anthropic has no
  dedicated JSON-schema response mode (no equivalent of OpenAI's `response_format`/Gemini's
  `response_schema`), so `structured_output` defaults to `"emulated"` and the gateway handles it
  entirely by prompt augmentation + extraction (R4); this adapter's `generate()` never inspects
  `req.response_schema`.

## Response mapping
`stop_reason`: `end_turn`→`stop`, `stop_sequence`→`stop`, `max_tokens`→`length`,
`tool_use`→`tool_calls` (also forced to `tool_calls` whenever any `tool_use` block is present).
Usage: `usage.input_tokens`/`output_tokens`; cached input tokens from
`usage.cache_read_input_tokens` (cache-write/creation tokens, `cache_creation_input_tokens`, are
not separately represented in the normalized `Usage` type and are not priced as cached in v1).

## Prompt caching
`cache_control: {"type": "ephemeral", "ttl": "5m" | "1h"}` is set on a content block to mark it
cacheable; not emitted by this adapter in v1 (no cache-control knob on the normalized types yet),
but `cache_read_input_tokens` is read and priced at the cached rate whenever Anthropic reports it
(e.g. from a cache populated by a previous identical system prompt).

## Error mapping
| Anthropic SDK exception | HTTP | Maps to |
| --- | --- | --- |
| `AuthenticationError`, `PermissionDeniedError` | 401, 403 | `AuthError` |
| `RateLimitError` | 429 | `RateLimited` (`retry_after_s` from the `retry-after` header if present) |
| `APITimeoutError` | — | `Timeout` |
| `APIConnectionError` | — | `Unavailable` |
| `BadRequestError`, message mentions length/context | 400 | `ContextLengthExceeded` (heuristic: Anthropic's `invalid_request_error` message text, not a structured code - see Quirks) |
| `BadRequestError` (otherwise) | 400 | `InvalidRequest` |
| `InternalServerError` | 5xx | `Unavailable` |
| `OverloadedError` / any `APIStatusError` with `status_code == 529` | 529 | `Unavailable` (a transient capacity signal, not a hard failure) |
| any other `APIStatusError` | — | `ProviderError` |

## Quirks
- Anthropic's error envelope is `{"type": "error", "error": {"type": "...", "message": "..."}}`;
  there is no separate structured field distinguishing "context too long" from other
  `invalid_request_error`s in the docs read, so this adapter matches on message text
  (`"too long"`, `"maximum context"`, `"context_length"`, `"max_tokens"`) - a heuristic, not a
  guaranteed-stable contract; verify against a live error if this ever misclassifies.
- `529 overloaded_error` is Anthropic-specific (not in the generic error taxonomy's HTTP codes);
  mapped to `Unavailable` since it means "try again," matching that class's retry semantics.

## Code and tests
Code: [core/llm_gateway/providers/anthropic.py](../../../core/llm_gateway/providers/anthropic.py).
Tests: [tests/llm_contract/test_anthropic.py](../../../tests/llm_contract/test_anthropic.py).
