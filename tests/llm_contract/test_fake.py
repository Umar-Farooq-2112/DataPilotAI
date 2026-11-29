"""Contract suite, `fake` (R18): no network by construction; included for coverage symmetry
with the other six kinds."""

from core.llm_gateway.providers.fake import FakeProvider
from core.llm_gateway.types import (
    CallContext,
    DecideRequest,
    DecisionQuestion,
    GenerateRequest,
    Message,
    TextPart,
)


async def test_generate_returns_text_and_nonzero_usage() -> None:
    provider = FakeProvider()
    req = GenerateRequest(
        model="fake-model",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    resp = await provider.generate(req)
    assert resp.text
    assert resp.usage.input_tokens > 0


async def test_decide_boolean_choice_score() -> None:
    provider = FakeProvider()
    req = DecideRequest(
        model="fake-model",
        input="state",
        questions=[DecisionQuestion(id="q", prompt="p", kind="boolean")],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    resp = await provider.decide(req)
    assert resp.decisions[0].question_id == "q"


async def test_health_ok() -> None:
    provider = FakeProvider()
    health = await provider.health()
    assert health.ok is True
