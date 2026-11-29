---
status: approved
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The unified LLM interface every provider adapter implements, plus gateway behavior, errors and tests.
---
# Unified LLM interface

App code never imports a provider SDK. Each provider is one adapter class that implements this
interface; the gateway adds routing, fallback, caching, budgets and the cost ledger identically
for every provider.

```mermaid
flowchart TB
  app["App code: ai_step, decide, analyzer, builder (asks for a tier, never a model)"] --> gw
  gw["LLM gateway: routing, fallback, circuit breaker, retries, cache, budget check, structured-output validation, cost ledger, tracing"] --> iface
  iface["ModelProvider interface: capabilities, generate, decide, health, map_error"] --> a1[openai] & a2[azure_openai] & a3[anthropic] & a4[gemini] & a5[openai_compatible] & a6["jev (decide)"] & a7[fake]
```

## Design rules
1. Only `core/llm_gateway/providers/*` imports provider SDKs (import-linter enforced).
2. Blocks ask for a **tier** (`small`, `mid`, `top`) or a **decision**; routing config picks the
   provider and model.
3. One normalized request and response: switching provider is a configuration change.
4. Adapters only translate. Routing, retries, caching, budgets and the ledger live in the gateway.
5. Capabilities are explicit. If a provider can't do something natively (structured output, tools),
   the gateway emulates it or refuses with a clear error. It never silently degrades.
6. Every call is async, has a timeout and carries `tenant_id`, `run_id`, `step_id`.
7. API keys come from the secrets store by reference; never in prompts, logs or error messages.

## Types (`core/llm_gateway/types.py`)
```python
from typing import Any, Literal, Protocol
from pydantic import BaseModel


class TextPart(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ToolCallPart(BaseModel):
    type: Literal["tool_call"] = "tool_call"
    id: str
    name: str
    arguments: dict[str, Any]


class ToolResultPart(BaseModel):
    type: Literal["tool_result"] = "tool_result"
    tool_call_id: str
    content: str
    is_error: bool = False


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: list[TextPart | ToolCallPart | ToolResultPart]


class ToolSpec(BaseModel):
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema


class CallContext(BaseModel):  # attached to every call: tracing and the cost ledger
    tenant_id: str
    run_id: str | None = None
    step_id: str | None = None
    purpose: str  # "ai_step", "analyzer.describe_table", "builder.workflow"
    idempotency_key: str | None = None


class GenerateRequest(BaseModel):
    model: str  # provider-specific id, filled in by the router
    messages: list[Message]
    system: str | None = None
    temperature: float | None = None
    max_output_tokens: int = 1024
    response_schema: dict[str, Any] | None = None  # JSON Schema for structured output
    tools: list[ToolSpec] = []
    tool_choice: Literal["auto", "none", "required"] = "auto"
    stop: list[str] = []
    timeout_s: float = 60.0
    context: CallContext


class Usage(BaseModel):
    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    reasoning_tokens: int = 0


class GenerateResponse(BaseModel):
    text: str | None
    parsed: dict[str, Any] | None  # set only when response_schema was given AND validated
    tool_calls: list[ToolCallPart] = []
    finish_reason: Literal["stop", "length", "tool_calls", "content_filter", "error"]
    usage: Usage
    provider: str
    model: str
    latency_ms: int
    provider_request_id: str | None = None


class DecisionQuestion(BaseModel):
    id: str
    prompt: str
    kind: Literal["choice", "score", "boolean"]
    choices: list[str] | None = None  # required when kind == "choice"


class DecideRequest(BaseModel):
    model: str
    input: str | dict[str, Any]  # text or JSON to judge
    questions: list[DecisionQuestion]  # one or many per call
    timeout_s: float = 10.0
    context: CallContext


class Decision(BaseModel):
    question_id: str
    choice: str | None = None
    score: float | None = None
    probability: float | None = None  # probability of the chosen answer, when available
    probabilities: dict[str, float] | None = None


class DecideResponse(BaseModel):
    decisions: list[Decision]
    usage: Usage
    provider: str
    model: str
    latency_ms: int
```

## Provider interface (`core/llm_gateway/provider.py`)
```python
class ModelCapabilities(BaseModel):
    generate: bool
    decide: bool
    structured_output: Literal["native", "emulated", "none"]
    tool_calling: bool
    streaming: bool  # reserved; stream() is added in v2
    prompt_caching: bool
    max_context_tokens: int
    max_output_tokens: int


class ProviderHealth(BaseModel):
    ok: bool
    latency_ms: int | None = None
    detail: str | None = None


class ModelProvider(Protocol):
    name: str  # "openai", "azure_openai", "anthropic", "gemini", ...

    def capabilities(self, model: str) -> ModelCapabilities: ...
    async def generate(self, req: GenerateRequest) -> GenerateResponse: ...
    async def decide(
        self, req: DecideRequest
    ) -> DecideResponse: ...  # raise UnsupportedCapability if not a decision model
    async def health(self) -> ProviderHealth: ...
    def map_error(self, exc: Exception) -> LLMError: ...  # provider error -> taxonomy below
```
Prices are not part of the provider: the gateway computes cost from the `model_prices` table.
`decide` on a text-only provider is handled by the gateway as a structured `generate`
(route `mode: structured_generate`), never inside an adapter.

## Structured output
| `structured_output` | Gateway behavior |
| --- | --- |
| `native` | Pass the JSON Schema to the provider's feature, then validate the result anyway |
| `emulated` | Add the schema to the instructions, extract the JSON, validate; on failure retry up to 2 times with the validation errors (repair retry) |
| `none` | The router skips this provider for requests that carry a `response_schema` |

If validation still fails, raise `StructuredOutputFailed`. `parsed` is only ever validated data.

## Error taxonomy
Each adapter's `map_error` converts SDK and HTTP errors into exactly one of these. All inherit
`LLMError` with `provider`, `model`, `retryable`, `retry_after_s` and a sanitized message
(no keys, no prompt text). An adapter never raises a raw SDK exception.

| Error | Meaning | Retry same provider | Fall back to next route |
| --- | --- | --- | --- |
| `RateLimited` | HTTP 429 or rate-limit error; may carry `retry_after_s` | Yes, after the wait, up to 3 times | Yes, after retries |
| `Timeout` | No response within `timeout_s` | Once | Yes |
| `Unavailable` | 5xx, connection error, outage | Yes, backoff, up to 2 times | Yes; counts toward circuit breaker |
| `AuthError` | Invalid or missing key, no access to model | No | Yes; raises a configuration alert |
| `InvalidRequest` | Bad parameters (HTTP 400): a bug in our request | No | No; the step fails |
| `ContextLengthExceeded` | Input too large | No | Only to a route with larger `max_context_tokens` |
| `ContentFiltered` | Provider safety filter blocked the call | No | No by default (configurable per route) |
| `UnsupportedCapability` | Model lacks a requested capability | No | Yes, to a route that has it |
| `StructuredOutputFailed` | Output invalid after repair retries | No | No in v1 (v2 escalates to a higher tier) |
| `BudgetExceeded` | Raised by the gateway before any call | No | No |
| `ProviderError` | Anything unrecognized | Once | Yes |

## Gateway (`core/llm_gateway/gateway.py`)
```python
Tier = Literal["small", "mid", "top"]


class LLMGateway:
    async def generate(
        self, tier: Tier, req: GenerateRequest, *, cacheable: bool = False
    ) -> GenerateResponse: ...
    async def decide(self, req: DecideRequest) -> DecideResponse: ...
```
`cacheable` (SPEC-004's one deliberate addition to this contract): only `generate()` calls marked
`cacheable=True` are looked up in and written to the Redis cache (step 3 below); `decide()` is
never cached. The gateway is built via `core.llm_gateway.get_gateway()` (dependency-injectable;
wired to Postgres and Redis) or, in tests, `core.llm_gateway.use_fake_gateway()`, which wires the
same `LLMGateway` class to in-memory doubles and one `fake` provider instance routed for every
tier, with no database and no Redis at all.
Call pipeline, in order:
1. **Resolve route:** look up the tier (or `decide`) in `model_routes`; get an ordered list of
   provider + model candidates; drop candidates lacking a needed capability (schema, tools, context size).
2. **Budget check:** estimate cost; refuse with `BudgetExceeded` if it would exceed the run or tenant
   budget (v1: log only).
3. **Cache lookup** (Redis, exact match on provider, model, messages, schema and settings) only when
   the request is marked cacheable; the key always includes `tenant_id`.
4. **Call the first candidate** with its timeout; apply the retry and fallback rules above; skip
   providers whose circuit breaker is open (5 consecutive `Unavailable`/`Timeout` → skipped for 60 s,
   then probed with one request).
5. **Validate structured output** and run repair retries.
6. **Record the cost entry** (provider, model, tokens, cached tokens, dollars) against `run_id` and
   `step_id`, including billed failed attempts.
7. **Emit a trace span and structured log** with ids, latency, tokens, cost, route taken. Prompts and
   responses are logged only when `LOG_LLM_CONTENT=true`, redacted first.

**Pricing:** `model_prices` holds price per million input, output and cached-input tokens plus an
effective date. Prices are entered from each provider's **current** price page when a model is added;
they are never copied from docs or code. A reconciliation test compares ledger totals to provider usage.

## Providers in v1
| `kind` | Covers | Config keys | Notes |
| --- | --- | --- | --- |
| `openai` | OpenAI API | `api_key_ref`, optional `base_url` | Reference implementation |
| `azure_openai` | Azure OpenAI | `endpoint`, `api_version`, `api_key_ref` | The route's `model` is the Azure **deployment name** |
| `anthropic` | Claude models | `api_key_ref` | |
| `gemini` | Google Gemini API | `api_key_ref` | Vertex AI auth can be added later as another auth mode |
| `openai_compatible` | Any server speaking the OpenAI chat API (Ollama, vLLM, LM Studio, OpenRouter, ...) | `base_url`, optional `api_key_ref`, `capabilities` | Capabilities can't be discovered, so they are declared in config |
| `jev` | Decision model (TypeSafe AI) | `gateway` (`vercel` \| `cloudflare`), `api_key_ref` | `decide` only; `gateway: vercel` confirmed against Vercel's current AI Gateway docs (`POST /v1/decisions`); `gateway: cloudflare` is UNCONFIRMED and refused at call time - see `docs/llm/providers/jev.md` |
| `fake` | Tests only | scripted responses, injected failures and latency | No network; used by engine, chaos and CI tests |

Later with no interface change: AWS Bedrock, Google Vertex AI, Mistral, others.

## Configuration (`config/llm.yaml`, seeded into the tables; editable in the UI)
Placeholders must be filled from each provider's current model list; do not hard-code model names in code.
```yaml
providers:
  - {name: openai,    kind: openai,            api_key_ref: secret://llm/openai}
  - {name: azure,     kind: azure_openai,      endpoint: "https://<resource>.openai.azure.com", api_version: "<from Azure docs>", api_key_ref: secret://llm/azure}
  - {name: anthropic, kind: anthropic,         api_key_ref: secret://llm/anthropic}
  - {name: gemini,    kind: gemini,            api_key_ref: secret://llm/gemini}
  - {name: local,     kind: openai_compatible, base_url: "http://host.docker.internal:11434/v1",
     capabilities: {structured_output: emulated, tool_calling: false, max_context_tokens: 8192, max_output_tokens: 2048}}
  - {name: jev,       kind: jev,               gateway: vercel, api_key_ref: secret://llm/jev}
  - {name: fake,      kind: fake}
routes:
  small:  [{provider: openai,    model: "<small model id>"}, {provider: gemini, model: "<small model id>"}]
  mid:    [{provider: anthropic, model: "<mid model id>"},   {provider: azure,  model: "<deployment name>"}]
  top:    [{provider: anthropic, model: "<top model id>"},   {provider: openai, model: "<top model id>"}]
  decide: [{provider: jev,       model: "<jev model id>"},   {provider: openai, model: "<small model id>", mode: structured_generate}]
```
In tests the `fake` provider is routed for every tier.

## Adding a provider
1. Create `core/llm_gateway/providers/<name>.py` implementing `ModelProvider` (the only place its SDK is imported).
2. Implement `capabilities`, `generate`, `decide` (if applicable), `health`, `map_error`; cover `map_error`
   with a table-driven test of real error samples.
3. Register the `kind` in the provider registry and the config schema.
4. Add `model_prices` rows from the provider's current price page.
5. Write `docs/llm/providers/<name>.md`: config keys, model naming, quirks, error mapping table.
6. Pass the contract tests. 7. Run step evals before adding it to a routing tier.

## Contract tests (`tests/llm_contract/`)
One suite, run against every provider, no network, in CI; live calls only with `LLM_LIVE_TESTS=1`
and real keys. **Implementation note:** the `openai`, `anthropic` and `google-genai` SDK versions
available at implementation time all build their HTTP client on a package called `httpx2`, not the
standard `httpx` that `respx`/`pytest-recording` (vcrpy) patch, so neither pre-approved mocking
dependency can record or replay an HTTP-level cassette for them. Each test instead constructs the
SDK's own real response/exception objects and monkeypatches only the provider's client call - see
`tests/llm_contract/_doubles.py` for the full rationale. `jev.py` calls plain `httpx` directly (not
an SDK client), so its test does use `respx` as originally intended.
- Plain `generate` returns text and non-zero usage; system prompt and multi-turn messages work.
- Structured output returns validated `parsed`, including the repair retry path.
- Tool-call round trip (if capability declared). `decide` for choice, score and boolean (if declared).
- `max_output_tokens` respected → `finish_reason = "length"`.
- Errors map correctly: bad key → `AuthError`; rate limit → `RateLimited` + `retry_after_s`; 5xx →
  `Unavailable`; timeout → `Timeout`; oversized input → `ContextLengthExceeded`.
- Cancelling the task cancels the HTTP request.
- Errors and logs contain no API keys and no prompt text.

**Acceptance for v1:** the same workflow runs end to end on at least two providers by changing
`routes` only; this doc and one doc per shipped provider exist.
