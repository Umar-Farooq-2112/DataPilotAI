"""`gateway.decide()`: native `decide` capability and `mode: structured_generate` (R4)."""

import json

import pytest

from core.llm_gateway.errors import ProviderError
from core.llm_gateway.providers.fake import FakeProvider
from core.llm_gateway.testing import use_fake_gateway
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecisionQuestion,
    GenerateRequest,
    GenerateResponse,
    TextPart,
    Usage,
)


def _decide_req(**overrides: object) -> DecideRequest:
    defaults: dict[str, object] = dict(
        model="",
        input="the build passed",
        questions=[DecisionQuestion(id="q1", prompt="did it pass?", kind="boolean")],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    defaults.update(overrides)
    return DecideRequest(**defaults)  # type: ignore[arg-type]


async def test_native_decide_path() -> None:
    h = use_fake_gateway()
    resp = await h.gateway.decide(_decide_req())
    assert resp.decisions[0].question_id == "q1"
    assert resp.provider == "fake"


async def test_structured_generate_mode_builds_a_prompt_and_parses_decisions() -> None:
    h = use_fake_gateway()
    h.route_source._candidates["decide"] = []
    h.route_source.add_route("decide", "fake", "fake-model", mode="structured_generate")
    schema_answer = {"decisions": [{"question_id": "q1", "choice": "true", "score": None}]}
    h.fake.queue_generate(
        GenerateResponse(
            text=json.dumps(schema_answer),
            finish_reason="stop",
            usage=Usage(input_tokens=5, output_tokens=5),
            provider="fake",
            model="fake-model",
            latency_ms=1,
        )
    )
    resp = await h.gateway.decide(_decide_req())
    assert resp.decisions[0].choice == "true"
    assert resp.decisions[0].probability is None  # R4: probability is None in this mode
    # the prompt sent to the provider carries the input and the question, never as instructions
    sent = h.fake.call_log[0].request
    assert isinstance(sent, GenerateRequest)
    first_part = sent.messages[0].content[0]
    assert isinstance(first_part, TextPart)
    assert "the build passed" in first_part.text
    assert "did it pass?" in first_part.text


async def test_decide_falls_back_when_first_candidate_lacks_decide_capability() -> None:
    h = use_fake_gateway()
    non_decide = FakeProvider()
    non_decide.set_capabilities(non_decide.capabilities("m").model_copy(update={"decide": False}))
    h.route_source._candidates["decide"] = []
    h.route_source.add_route("decide", "weak", "weak-model", mode="decide")
    h.route_source.add_provider("weak", non_decide)
    h.route_source.add_route("decide", "fake", "fake-model", mode="decide")
    resp = await h.gateway.decide(_decide_req())
    assert resp.provider == "fake"
    assert len(non_decide.call_log) == 0


async def test_no_decide_routes_raises_provider_error() -> None:
    h = use_fake_gateway(tiers=("small", "mid", "top"))
    with pytest.raises(ProviderError):
        await h.gateway.decide(_decide_req())
