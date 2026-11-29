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
