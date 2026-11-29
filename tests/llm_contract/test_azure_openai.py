"""Contract suite, `azure_openai` (R18): same wire format as `openai`; `model` is the deployment
name. Doc: docs/llm/providers/azure_openai.md.
"""

import openai
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import CompletionUsage

from core.llm_gateway.config import AzureOpenAIConfig
from core.llm_gateway.errors import AuthError, Unavailable
from core.llm_gateway.providers.azure_openai import build
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tests.llm_contract._doubles import make_http_response, patch_create


def _req() -> GenerateRequest:
    return GenerateRequest(
        model="my-deployment",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )


async def test_generate_uses_the_deployment_name_as_model() -> None:
    provider = build(
        "azure",
        AzureOpenAIConfig(endpoint="https://r.openai.azure.com", api_version="2024-10-21"),
        "key",
    )
    completion = ChatCompletion(
        id="chatcmpl-1",
        object="chat.completion",
        created=1,
        model="my-deployment",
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
    assert resp.model == "my-deployment"


async def test_auth_error_maps() -> None:
    provider = build(
        "azure",
        AzureOpenAIConfig(endpoint="https://r.openai.azure.com", api_version="2024-10-21"),
        "bad-key",
    )
    exc = openai.AuthenticationError("Access denied", response=make_http_response(401), body=None)
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected AuthError")
    except AuthError:
        pass


async def test_5xx_maps_to_unavailable() -> None:
    provider = build(
        "azure",
        AzureOpenAIConfig(endpoint="https://r.openai.azure.com", api_version="2024-10-21"),
        "key",
    )
    exc = openai.InternalServerError("server error", response=make_http_response(500), body=None)
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected Unavailable")
    except Unavailable:
        pass
