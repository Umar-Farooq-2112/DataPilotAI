---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The jev provider adapter - doc URLs, date checked, confirmed vs UNCONFIRMED request mapping, error table.
---
# Provider: jev

**`jev` (TypeSafe AI) is a real, documented, current product.** Initial concern that it might be
fictional was wrong: it is "TypeSafe AI's System One decision model" - state goes in, typed
Choice/Score/Boolean answers come out - and Vercel's AI Gateway fronts it with its own first-party,
dated documentation.

**Doc URLs used, date checked 2026-11-29:**
- https://vercel.com/docs/ai-gateway/modalities/decision (dated `last_updated: 2026-10-07` in its own front matter)
- https://vercel.com/docs/ai-gateway/sdks-and-apis/openai-decisions (linked from the above; not separately fetched - its exact field list is partly inferred, see UNCONFIRMED below)
- https://vercel.com/kb/jev-from-typesafe-ai (fetched; contained only prose, no further field-level detail beyond the decision modality page)
- https://vercel.com/changelog/ai-gateway-now-supports-typesafe-clients-and-an-http-api-for-jev (found via search, not separately fetched)

## CONFIRMED (from the dated page above, as a literal example)
- Endpoint: `POST https://ai-gateway.vercel.sh/v1/decisions`, `Authorization: Bearer <api key>`,
  `Content-Type: application/json`.
- The `predicate` (our `"boolean"`) question/answer shape, shown as a literal `curl` example:
  request `{"model": "typesafe-ai/jev", "input": "...", "questions": [{"type": "predicate",
  "name": "...", "instructions": "..."}]}`; response
  `{"answers": [{"type": "predicate", "name": "...", "probability": 0.98}], "model": "...",
  "provider_metadata": {...}, "usage": {"input_tokens", "output_tokens", "total_tokens"}}`.
- Pricing/usage: billed per token like any model call; reported in the same `usage` object.
- `/v1/evaluate` is a deprecated predecessor with a different (object-keyed) shape; this adapter
  targets the current `/v1/decisions` only.

## UNCONFIRMED (flagged prominently, as instructed - do not treat as ground truth)
The **raw HTTP** `choice` and `score` question/answer field names at `/v1/decisions` were **not**
shown as a literal JSON example on any page read. They are inferred from two secondary sources:
the AI SDK's `decide()` TypeScript shapes (`criteria: {billing: "...", shipping: "..."}` for
choice, `criteria: ["poor", "fair", ...]` for score - a *different*, SDK-level shape, not the raw
HTTP body), and the docs' own `/v1/evaluate` → `/v1/decisions` migration table, which gives:
`choice` → `choices: [{value, description}]`, `score` → `levels: [{label}]`. This adapter sends
`choices: [{value, description}]` for a `choice` question (`jev.py::_question_payload`) and
expects a response shaped like the AI SDK's analogous answer (`{"type": "choice", "name",
"choice", "probabilities"}` / `{"type": "score", "name", "score", "probabilities"}`) by
extrapolation from the `predicate` shape plus the AI SDK's `result.answers` examples. **This is a
documented guess, not a confirmed contract.** `tests/llm_contract/test_jev.py`'s
`test_choice_question_inferred_shape` is marked `xfail` specifically for this reason; only the
`predicate`/boolean path has a fully confirmed, passing contract test.

**`gateway: "cloudflare"` is UNCONFIRMED and NOT implemented.** No authoritative, current
Cloudflare Workers AI documentation describing a Jev/TypeSafe AI decision endpoint was found
during implementation (Cloudflare Workers AI's own text-classification models, if any, are a
separate, undocumented-here question). Selecting `gateway: "cloudflare"` raises a clear
`ProviderError` pointing back at this note rather than guessing a request shape
(`jev.py::JevProvider.decide`).

## Config
`core/llm_gateway/config.py`'s `JevConfig`: `gateway` (`"vercel"` confirmed and implemented;
`"cloudflare"` accepted by the schema but refused at call time, see above). `api_key_ref` as usual.

## Request/response mapping (confirmed path only)
| Normalized | Jev (`/v1/decisions`) |
| --- | --- |
| `DecisionQuestion.kind == "boolean"` | `{"type": "predicate", "name": <id>, "instructions": <prompt>}` |
| `DecideRequest.input` (string or JSON) | `input` (JSON values are `json.dumps`-ed to a string) |
| `Decision.choice`/`probability` | from `{"type": "predicate", "probability": <0..1>}`: `choice` is derived as `"true"` if `probability >= 0.5` else `"false"` (Jev's predicate answer carries only a probability, no literal true/false string) |
| `Usage.input_tokens`/`output_tokens` | `usage.input_tokens`/`output_tokens` |

`capabilities()`: `generate=false` (decide-only, `UnsupportedCapability` if called),
`decide=true`, `structured_output="none"`, `tool_calling=false`.

## Error mapping
| HTTP status | Maps to |
| --- | --- |
| 401, 403 | `AuthError` |
| 429 | `RateLimited` (`retry_after_s` from the `Retry-After` header if present) |
| 400 | `InvalidRequest` |
| 5xx | `Unavailable` |
| other | `ProviderError` |

(`httpx` timeouts/connection errors map to `Timeout`/`Unavailable` respectively - see `jev.py`.)

## Code and tests
Code: [core/llm_gateway/providers/jev.py](../../../core/llm_gateway/providers/jev.py). Its module
docstring repeats the confirmed/unconfirmed split above right next to the code it describes.
Tests: [tests/llm_contract/test_jev.py](../../../tests/llm_contract/test_jev.py) (the predicate
path, auth header, error mapping and the cloudflare refusal all pass; the choice-shape test is
`xfail` with the reason above).
