"""Structured-output repair through the gateway (R4), acceptance criterion 7."""

import pytest

from core.llm_gateway.errors import StructuredOutputFailed
from core.llm_gateway.testing import use_fake_gateway
from core.llm_gateway.types import GenerateResponse, Usage
from tests.unit.llm_gateway.conftest import make_request

SCHEMA = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}


def _raw(text: str) -> GenerateResponse:
    return GenerateResponse(
        text=text,
        finish_reason="stop",
        usage=Usage(input_tokens=1, output_tokens=1),
        provider="fake",
        model="fake-model",
        latency_ms=0,
    )


async def test_one_repair_retry_succeeds_and_sets_parsed() -> None:
    h = use_fake_gateway()
    h.fake.queue_generate(_raw("not json"))
    h.fake.queue_generate(_raw('{"answer": "42"}'))
    resp = await h.gateway.generate("small", make_request(response_schema=SCHEMA))
    assert resp.parsed == {"answer": "42"}
    assert len(h.cost_ledger.entries) == 2
    assert all(e["status"] == "ok" for e in h.cost_ledger.entries)


async def test_two_failed_repairs_raise_structured_output_failed_both_billed() -> None:
    h = use_fake_gateway()
    for _ in range(3):
        h.fake.queue_generate(_raw("still not json"))
    with pytest.raises(StructuredOutputFailed):
        await h.gateway.generate("small", make_request(response_schema=SCHEMA))
    assert len(h.cost_ledger.entries) == 3
    assert all(e["status"] == "ok" for e in h.cost_ledger.entries)


async def test_no_fallback_after_structured_output_failed() -> None:
    from core.llm_gateway.providers.fake import FakeProvider

    h = use_fake_gateway()
    other = FakeProvider()
    h.route_source.add_route("small", "other", "other-model")
    h.route_source.add_provider("other", other)
    for _ in range(3):
        h.fake.queue_generate(_raw("nope"))
    with pytest.raises(StructuredOutputFailed):
        await h.gateway.generate("small", make_request(response_schema=SCHEMA))
    assert len(other.call_log) == 0


async def test_valid_first_reply_needs_no_repair() -> None:
    h = use_fake_gateway()
    h.fake.queue_generate(_raw('{"answer": "ok"}'))
    resp = await h.gateway.generate("small", make_request(response_schema=SCHEMA))
    assert resp.parsed == {"answer": "ok"}
    assert len(h.cost_ledger.entries) == 1


# Reproduces a real bug (found testing the knowledge-map pipeline end to end against a live Azure
# gpt-5-mini deployment): the gateway sent an openai-family ("strict" JSON schema) provider a
# normalized schema (every property forced `required`, optional ones widened to admit `null`) but
# then validated the reply against the *original*, un-widened schema - so a model forced by strict
# mode to emit `"optional": null` for a property that was never required always failed validation,
# exhausting every repair retry no matter what the model replied.
OPTIONAL_FIELD_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}, "note": {"type": "string"}},
    "required": ["answer"],
}


async def test_strict_kind_validates_against_the_same_normalized_schema_it_sent() -> None:
    h = use_fake_gateway()
    # Re-tag the already-routed "fake" provider as an openai-family kind so the gateway's
    # strict-JSON-schema normalization branch fires, while still controlling its reply directly.
    h.route_source.add_provider("fake", h.fake, kind="azure_openai")
    # Strict mode forces every property present; a model with nothing to put in an originally-
    # optional field emits `null` for it, exactly like a real strict-mode Azure/OpenAI reply would.
    h.fake.queue_generate(_raw('{"answer": "ok", "note": null}'))

    resp = await h.gateway.generate("small", make_request(response_schema=OPTIONAL_FIELD_SCHEMA))

    assert resp.parsed == {"answer": "ok", "note": None}
