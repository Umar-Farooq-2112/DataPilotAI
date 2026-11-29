---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The gemini provider adapter - doc URLs, date checked, request mapping, error table, quirks.
---
# Provider: gemini

**Doc URLs used, date checked 2026-11-29:**
- https://ai.google.dev/api/generate-content (redirected to aistudio.google.com/api-reference/generate-content)
- The installed `google-genai` SDK's own Pydantic models (`google.genai.types`, `google.genai.errors`),
  inspected directly at implementation time - the field names below were confirmed against the
  real, installed classes, not only against the web docs, because the docs' JSON examples don't
  show every field this adapter needed (see Quirks).

SDK: `google-genai` (`genai.Client(api_key=...).aio.models.generate_content(...)`).

## Config
`core/llm_gateway/config.py`'s `GeminiConfig`: no fields beyond the row's `api_key_ref`.

## Request mapping
- `system` and any `role == "system"` message text fold into `GenerateContentConfig
  .system_instruction` (Gemini has no `system` role in `contents`).
- Roles: Gemini has only `"user"` and `"model"` (not `"assistant"`); normalized `assistant` →
  `"model"`, everything else (including `"tool"`) → `"user"`. A tool result continues the user
  turn as a `functionResponse` part (**unconfirmed**: which role a function-response turn should
  use is not sharply specified in the docs read; `"user"` is this adapter's best-documented guess
  - verify against a live multi-turn tool call before relying on it in production).
- `max_output_tokens` → `GenerateContentConfig.max_output_tokens`; `stop` → `.stop_sequences`.
- Tools: `tools=[Tool(function_declarations=[FunctionDeclaration(name, description,
  parameters_json_schema)])]` - **`parameters_json_schema`, not `parameters`**: the latter field
  expects the SDK's own `Schema` type, not a raw JSON Schema dict; this was only discovered by
  inspecting the installed SDK's Pydantic field type annotations directly, not from the docs page.
- `response_schema` (native): `config.response_mime_type = "application/json"` and
  `config.response_json_schema = <the raw JSON Schema>` - again `response_json_schema`, not
  `response_schema` (same raw-dict-vs-`Schema`-type distinction).

## Response mapping
`finish_reason`: Gemini's `types.FinishReason` is a **str-subclass enum** whose value is the bare
word (`"STOP"`, `"MAX_TOKENS"`, ...); mapping must compare the enum value directly, not
`str(finish_reason)`, which instead renders as `"FinishReason.STOP"` and would never match (this
was a real bug caught by the contract tests - see the implementation commit). Mapped:
`STOP`→`stop`, `MAX_TOKENS`→`length`, `SAFETY`/`RECITATION`/`LANGUAGE`/`BLOCKLIST`/`SPII`/
`PROHIBITED_CONTENT`→`content_filter`, `MALFORMED_FUNCTION_CALL`→`error`; forced to `tool_calls`
whenever a `functionCall` part is present. Usage:
`usage_metadata.prompt_token_count`/`candidates_token_count`; cached tokens from
`cached_content_token_count`; reasoning tokens from `thoughts_token_count`.

## Error mapping
| google-genai exception | Maps to |
| --- | --- |
| `errors.ClientError` with `.code in (401, 403)` | `AuthError` |
| `errors.ClientError` with `.code == 429` | `RateLimited` |
| `errors.ClientError` with `.code == 400`, message mentions token/context size | `ContextLengthExceeded` (heuristic) |
| `errors.ClientError` with `.code == 400` (otherwise) | `InvalidRequest` |
| `errors.ClientError` (other codes) | `ProviderError` |
| `errors.ServerError` (5xx) | `Unavailable` |
| `TimeoutError` | `Timeout` |
| any other `errors.APIError` | `ProviderError` |

**Quirk found during implementation:** `APIError` exposes both `.code` (`int`, the real HTTP
status) and `.status` (`str`, e.g. `"UNAUTHENTICATED"`); an earlier draft of this adapter read
`.status` where it meant the numeric code, which `mypy --strict` caught (`str` compared to `int`
literals) before it shipped.

## Quirks
- `response_json_schema`/`parameters_json_schema` vs `response_schema`/`parameters`: both pairs
  exist on the SDK's config objects; only the `_json_schema`-suffixed ones accept a plain dict.
  Not stated plainly on the docs page read; confirmed by inspecting
  `google.genai.types.GenerateContentConfig.model_fields` directly.
- Automatic retry: the SDK itself retries transient 429/5xx errors internally (per Google's own
  docs) before this adapter's exception ever fires; the gateway's own retry/backoff (R4) therefore
  layers on top of, not instead of, some amount of SDK-level retrying already happening for a
  subset of failures.

## Code and tests
Code: [core/llm_gateway/providers/gemini.py](../../../core/llm_gateway/providers/gemini.py).
Tests: [tests/llm_contract/test_gemini.py](../../../tests/llm_contract/test_gemini.py).
