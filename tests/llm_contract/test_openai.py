"""Contract suite, `openai` (R18). See `_doubles.py` for why this mocks the SDK client method
directly instead of using a cassette. Doc: docs/llm/providers/openai.md.
"""

import openai
from openai.types.chat import ChatCompletion, ChatCompletionMessage
from openai.types.chat.chat_completion import Choice
from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

from core.llm_gateway.config import OpenAIConfig
from core.llm_gateway.errors import AuthError, ContextLengthExceeded, InvalidRequest, RateLimited
from core.llm_gateway.providers.openai import build
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tests.llm_contract._doubles import make_http_response, patch_create


def _req(**overrides: object) -> GenerateRequest:
    defaults: dict[str, object] = dict(
        model="gpt-test",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    defaults.update(overrides)
    return GenerateRequest(**defaults)  # type: ignore[arg-type]


def _completion(**overrides: object) -> ChatCompletion:
    defaults: dict[str, object] = dict(
        id="chatcmpl-1",
        object="chat.completion",
        created=1,
        model="gpt-test",
        choices=[
            Choice(
                index=0,
                finish_reason="stop",
                message=ChatCompletionMessage(role="assistant", content="hi there"),
            )
        ],
        usage=CompletionUsage(
            prompt_tokens=10,
            completion_tokens=4,
            total_tokens=14,
            prompt_tokens_details=PromptTokensDetails(cached_tokens=2),
        ),
    )
    defaults.update(overrides)
    return ChatCompletion(**defaults)  # type: ignore[arg-type]


async def test_generate_returns_text_and_usage_with_cached_tokens() -> None:
    provider = build("openai", OpenAIConfig(), "sk-test")
    patch_create(provider, "_client.chat.completions.create", result=_completion())
    resp = await provider.generate(_req())
    assert resp.text == "hi there"
    assert resp.usage.input_tokens == 10
    assert resp.usage.output_tokens == 4
    assert resp.usage.cached_input_tokens == 2
    assert resp.finish_reason == "stop"


async def test_length_finish_reason_maps_through() -> None:
    provider = build("openai", OpenAIConfig(), "sk-test")
    choice = Choice(
        index=0,
        finish_reason="length",
        message=ChatCompletionMessage(role="assistant", content="cut off"),
    )
    patch_create(provider, "_client.chat.completions.create", result=_completion(choices=[choice]))
    resp = await provider.generate(_req(max_output_tokens=1))
    assert resp.finish_reason == "length"


async def test_auth_error_maps_to_autherror() -> None:
    provider = build("openai", OpenAIConfig(), "sk-bad")
    exc = openai.AuthenticationError(
        "Error code: 401 - Incorrect API key",
        response=make_http_response(401),
        body={"error": {"message": "Incorrect API key"}},
    )
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected AuthError")
    except AuthError as mapped:
        assert "key" not in str(mapped).lower()  # sanitized: no key material in the message


async def test_rate_limit_maps_with_retry_after() -> None:
    provider = build("openai", OpenAIConfig(), "sk-test")
    exc = openai.RateLimitError(
        "rate limited", response=make_http_response(429, headers={"retry-after": "7"}), body=None
    )
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected RateLimited")
    except RateLimited as mapped:
        assert mapped.retry_after_s == 7.0


async def test_context_length_exceeded_maps_by_error_code() -> None:
    provider = build("openai", OpenAIConfig(), "sk-test")
    exc = openai.BadRequestError(
        "context too long",
        response=make_http_response(400),
        body={"error": {"message": "too long", "code": "context_length_exceeded"}},
    )
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected ContextLengthExceeded")
    except ContextLengthExceeded:
        pass


async def test_other_bad_request_maps_to_invalid_request() -> None:
    provider = build("openai", OpenAIConfig(), "sk-test")
    exc = openai.BadRequestError(
        "bad param", response=make_http_response(400), body={"error": {"message": "bad param"}}
    )
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected InvalidRequest")
    except InvalidRequest:
        pass


async def test_no_secrets_in_the_mapped_error_message() -> None:
    provider = build("openai", OpenAIConfig(), "sk-live-SUPERSECRETVALUE")
    exc = openai.AuthenticationError(
        "Error code: 401 - Incorrect API key provided: sk-live-SUPERSECRETVALUE",
        response=make_http_response(401),
        body=None,
    )
    patch_create(provider, "_client.chat.completions.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected AuthError")
    except AuthError as mapped:
        assert "SUPERSECRETVALUE" not in str(mapped)
