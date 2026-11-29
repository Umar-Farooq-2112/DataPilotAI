---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The openai_compatible provider adapter - doc URLs, date checked, request mapping, error table, quirks.
---
# Provider: openai_compatible

**Doc URLs used, date checked 2026-11-29:**
- https://docs.ollama.com/api/openai-compatibility
- https://docs.vllm.ai/en/stable/serving/openai_compatible_server.html
- https://openrouter.ai/docs/guides/features/compatibility

SDK: `openai` (`AsyncOpenAI` with a custom `base_url`). Same wire format as
[openai.md](openai.md); confirmed against Ollama, vLLM and OpenRouter, which all implement
`/v1/chat/completions` closely enough that the `openai` SDK works with `base_url` + a dummy or
real `api_key`.

## Config
`core/llm_gateway/config.py`'s `OpenAICompatibleConfig`: `base_url` (required), `capabilities`
(required, since capabilities can't be discovered - R3):
`structured_output` (`"native"`/`"emulated"`/`"none"`, default `"emulated"`), `tool_calling`
(default `false`), `max_context_tokens`, `max_output_tokens`. `decide` is **always** `false`
regardless of config: no chat-completions-shaped server exposes a native decision endpoint in v1
(a `decide` tier route against this kind must use `mode: structured_generate`).

## Known per-backend quirks
- **Ollama** (`base_url='http://localhost:11434/v1'`, dummy `api_key`): `tool_choice`,
  `logit_bias`, `logprobs` and `n` are documented as unsupported in chat completions.
- **vLLM**: non-standard extra params (e.g. `top_k`) go through the SDK's `extra_body=`, not
  exposed by this adapter in v1.
- **OpenRouter** (`base_url="https://openrouter.ai/api/v1"`): tool calls only route to providers
  that natively support tool use; routing-specific options go through `extra_body`, not exposed
  here.
- Streamed responses' `usage` field varies by backend (some omit it unless
  `stream_options.include_usage` is set) - not applicable in v1 (no streaming, R1/out of scope).

## Error mapping
Identical to [openai.md](openai.md)'s table - same SDK, same exception classes - but a
self-hosted server's error bodies may not match OpenAI's exact shape (e.g. no `error.code`), so
`ContextLengthExceeded` detection (a text-hint match) is less reliable here than against the real
OpenAI API; most such backends will surface as `InvalidRequest` instead.

## Code and tests
Code: [core/llm_gateway/providers/openai_compatible.py](../../../core/llm_gateway/providers/openai_compatible.py).
Tests: [tests/llm_contract/test_openai_compatible.py](../../../tests/llm_contract/test_openai_compatible.py).
