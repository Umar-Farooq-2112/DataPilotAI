---
status: implemented
owner: core/llm_gateway
last_reviewed: 2026-11-29
purpose: The fake provider - no network, scripted behavior, used by almost every spec's tests.
---
# Provider: fake

No doc URLs: `fake` makes no network calls and has no external API to document. This page exists
only for coverage symmetry with the other six kinds (every registered provider `kind` needs a doc,
checked by `tools/docs_check/node_provider_coverage.py`).

## Behavior
- **Scripted queue:** `queue_generate(GenerateResponse | LLMError, delay_s=0.0)`,
  `queue_decide(...)`, `queue_health(...)`. Each queued item is consumed exactly once, in FIFO
  order, by the matching method; an `LLMError` instance is raised instead of returned.
- **Deterministic default:** with nothing queued, `generate()` returns a stable, input-derived
  reply (`fake response [<hash>] to: <last user text>`) so cache-key and idempotency tests can rely
  on identical input producing identical output. If `response_schema` is set, the default reply is
  valid JSON matching the schema's shape instead (a string/number/boolean stub per property),
  never the adapter's own `parsed` field (that's always left `None` - only the gateway sets
  `parsed`, per the structured-output pipeline, R4).
- **Call log:** every `generate`/`decide`/`health` call is recorded in `call_log` (kind + the
  request object), for test assertions.
- **Capabilities:** `generate=true`, `decide=true`, `structured_output="native"`,
  `tool_calling=true`, overridable via `set_capabilities()`.

## `use_fake_gateway()`
`core/llm_gateway/testing.py`'s `use_fake_gateway()` builds a full `LLMGateway` wired to one
`FakeProvider` instance (routed for every tier, per docs/llm/interface.md's "In tests the `fake`
provider is routed for every tier") plus in-memory doubles for routes, the cost ledger and the
cache - no database, no Redis. This is the test helper required by R9; almost every later spec's
tests are expected to build their gateway this way instead of using real models.

## Code and tests
Code: [core/llm_gateway/providers/fake.py](../../../core/llm_gateway/providers/fake.py),
[core/llm_gateway/testing.py](../../../core/llm_gateway/testing.py). Tests:
[tests/unit/llm_gateway/test_fake_provider.py](../../../tests/unit/llm_gateway/test_fake_provider.py),
[tests/llm_contract/test_fake.py](../../../tests/llm_contract/test_fake.py), and implicitly every
test in [tests/unit/llm_gateway/](../../../tests/unit/llm_gateway/) that calls `use_fake_gateway()`.
