"""The `fake` provider (R3): scripted responses, injected failures, a deterministic default,
and a call log.
"""

import pytest

from core.llm_gateway.errors import RateLimited
from core.llm_gateway.providers.fake import FakeProvider
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecisionQuestion,
    GenerateResponse,
    Usage,
)
from tests.unit.llm_gateway.conftest import make_request


async def test_deterministic_default_is_stable_for_identical_input() -> None:
    provider = FakeProvider()
    req = make_request("same input")
    r1 = await provider.generate(req)
    r2 = await provider.generate(req)
    assert r1.text == r2.text
    assert r1.usage.input_tokens > 0


async def test_deterministic_default_varies_with_input() -> None:
    provider = FakeProvider()
    r1 = await provider.generate(make_request("alpha"))
    r2 = await provider.generate(make_request("beta"))
    assert r1.text != r2.text


async def test_queued_response_is_returned_once_then_falls_back_to_default() -> None:
    provider = FakeProvider()
    scripted = GenerateResponse(
        text="scripted",
        finish_reason="stop",
        usage=Usage(input_tokens=1, output_tokens=1),
        provider="fake",
        model="fake-model",
        latency_ms=0,
    )
    provider.queue_generate(scripted)
    first = await provider.generate(make_request())
    second = await provider.generate(make_request())
    assert first.text == "scripted"
    assert second.text != "scripted"


async def test_queued_failure_is_raised() -> None:
    provider = FakeProvider()
    provider.queue_generate(RateLimited("rl", provider="fake", model="m", retry_after_s=1))
    with pytest.raises(RateLimited):
        await provider.generate(make_request())


async def test_call_log_records_every_call() -> None:
    provider = FakeProvider()
    await provider.generate(make_request("one"))
    await provider.generate(make_request("two"))
    assert len(provider.call_log) == 2
    assert provider.call_log[0].kind == "generate"


async def test_decide_boolean_choice_score_defaults() -> None:
    provider = FakeProvider()
    req = DecideRequest(
        model="m",
        input="state",
        questions=[
            DecisionQuestion(id="b", prompt="p", kind="boolean"),
            DecisionQuestion(id="c", prompt="p", kind="choice", choices=["x", "y"]),
            DecisionQuestion(id="s", prompt="p", kind="score"),
        ],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    resp = await provider.decide(req)
    by_id = {d.question_id: d for d in resp.decisions}
    assert by_id["b"].choice == "true"
    assert by_id["c"].choice == "x"
    assert by_id["s"].score == 0.5


async def test_deterministic_default_with_response_schema_is_valid_json_for_schema() -> None:
    import json

    provider = FakeProvider()
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}, "n": {"type": "integer"}},
    }
    resp = await provider.generate(make_request(response_schema=schema))
    data = json.loads(resp.text or "")
    assert set(data.keys()) == {"answer", "n"}


async def test_deterministic_default_handles_nested_objects_arrays_and_enums() -> None:
    """Regression: a real bug found end to end against `core/analyzer/meanings.py`'s
    `RESPONSE_SCHEMA` - a nested `object` property or an `array` of objects used to come back as
    the literal string "fake", which fails validation against any real nested schema."""
    import json

    provider = FakeProvider()
    schema = {
        "type": "object",
        "properties": {
            "table": {
                "type": "object",
                "properties": {
                    "role": {"type": "string", "enum": ["fact", "dimension"]},
                    "confidence": {"type": "number"},
                },
                "required": ["role", "confidence"],
            },
            "columns": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "pii": {"type": "boolean"},
                    },
                    "required": ["name", "pii"],
                },
            },
        },
        "required": ["table", "columns"],
    }
    resp = await provider.generate(make_request(response_schema=schema))
    data = json.loads(resp.text or "")
    assert isinstance(data["table"], dict)
    assert data["table"]["role"] == "fact"  # the enum's first value, not the literal "fake"
    assert isinstance(data["table"]["confidence"], int | float)
    assert isinstance(data["columns"], list)
    assert len(data["columns"]) == 1
    assert data["columns"][0]["pii"] is True
