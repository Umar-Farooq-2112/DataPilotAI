"""Contract suite, `openai_compatible` (R18): capabilities are declared in config, not discovered.
Doc: docs/llm/providers/openai_compatible.md.
"""

import openai
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import CompletionUsage

from core.llm_gateway.config import DeclaredCapabilities, OpenAICompatibleConfig
from core.llm_gateway.errors import Unavailable, UnsupportedCapability
from core.llm_gateway.providers.openai_compatible import build
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tests.llm_contract._doubles import make_request, patch_create


def _req() -> GenerateRequest:
    return GenerateRequest(
        model="llama3",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )


def _config(**caps: object) -> OpenAICompatibleConfig:
    return OpenAICompatibleConfig(
        base_url="http://localhost:11434/v1",
        capabilities=DeclaredCapabilities(**caps),  # type: ignore[arg-type]
    )


async def test_declared_capabilities_are_conservative_by_default() -> None:
    provider = build("local", _config(), None)
    caps = provider.capabilities("llama3")
    assert caps.structured_output == "emulated"
    assert caps.tool_calling is False
    assert caps.decide is False  # never true: no chat-completions server has a decide endpoint


async def test_generate_against_a_declared_capable_server() -> None:
    provider = build("local", _config(tool_calling=True), "unused")
    completion = ChatCompletion(
        id="1",
        object="chat.completion",
        created=1,
        model="llama3",
        choices=[
            Choice(
                index=0,
                finish_reason="stop",
                message=ChatCompletionMessage(role="assistant", content="hi"),
            )
        ],
        usage=CompletionUsage(prompt_tokens=1, completion_tokens=1, total_tokens=2),
    )
    patch_create(provider, "_client.chat.completions.create", result=completion)
    resp = await provider.generate(_req())
    assert resp.text == "hi"


async def test_decide_always_unsupported() -> None:
    provider = build("local", _config(), None)
    from core.llm_gateway.types import DecideRequest, DecisionQuestion

    req = DecideRequest(
        model="llama3",
        input="x",
        questions=[DecisionQuestion(id="q", prompt="p", kind="boolean")],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    try:
        await provider.decide(req)
        raise AssertionError("expected UnsupportedCapability")
    except UnsupportedCapability:
        pass


async def test_connection_error_maps_to_unavailable() -> None:
    provider = build("local", _config(), None)
    exc = openai.APIConnectionError(request=make_request())
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected Unavailable")
    except Unavailable:
        pass
