"""Contract suite, `anthropic` (R18). Doc: docs/llm/providers/anthropic.md."""

import anthropic
from anthropic.types import Message as AnthropicMessage
from anthropic.types import TextBlock
from anthropic.types import Usage as AnthropicUsage

from core.llm_gateway.config import AnthropicConfig
from core.llm_gateway.errors import AuthError, ContextLengthExceeded, RateLimited, Unavailable
from core.llm_gateway.providers.anthropic import build
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tests.llm_contract._doubles import make_http_response, patch_create


def _req(**overrides: object) -> GenerateRequest:
    defaults: dict[str, object] = dict(
        model="claude-test",
        system="be terse",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    defaults.update(overrides)
    return GenerateRequest(**defaults)  # type: ignore[arg-type]


def _message(**overrides: object) -> AnthropicMessage:
    defaults: dict[str, object] = dict(
        id="msg_1",
        type="message",
        role="assistant",
        model="claude-test",
        content=[TextBlock(type="text", text="hi there")],
        stop_reason="end_turn",
        stop_sequence=None,
        usage=AnthropicUsage(input_tokens=10, output_tokens=4, cache_read_input_tokens=3),
    )
    defaults.update(overrides)
    return AnthropicMessage(**defaults)  # type: ignore[arg-type]


async def test_generate_returns_text_and_usage_with_cached_tokens() -> None:
    provider = build("anthropic", AnthropicConfig(), "key")
    patch_create(provider, "_client.messages.create", result=_message())
    resp = await provider.generate(_req())
    assert resp.text == "hi there"
    assert resp.usage.input_tokens == 10
    assert resp.usage.cached_input_tokens == 3
    assert resp.finish_reason == "stop"


async def test_max_tokens_stop_reason_maps_to_length() -> None:
    provider = build("anthropic", AnthropicConfig(), "key")
    patch_create(provider, "_client.messages.create", result=_message(stop_reason="max_tokens"))
    resp = await provider.generate(_req(max_output_tokens=4))
    assert resp.finish_reason == "length"


async def test_auth_error_maps() -> None:
    provider = build("anthropic", AnthropicConfig(), "bad")
    exc = anthropic.AuthenticationError("bad key", response=make_http_response(401), body=None)
    patch_create(provider, "_client.messages.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected AuthError")
    except AuthError:
        pass


async def test_rate_limit_maps_with_retry_after() -> None:
    provider = build("anthropic", AnthropicConfig(), "key")
    exc = anthropic.RateLimitError(
        "rate limited", response=make_http_response(429, headers={"retry-after": "5"}), body=None
    )
    patch_create(provider, "_client.messages.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected RateLimited")
    except RateLimited as mapped:
        assert mapped.retry_after_s == 5.0


async def test_overloaded_529_maps_to_unavailable() -> None:
    provider = build("anthropic", AnthropicConfig(), "key")
    exc = anthropic.OverloadedError("overloaded", response=make_http_response(529), body=None)
    patch_create(provider, "_client.messages.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected Unavailable")
    except Unavailable:
        pass


async def test_bad_request_mentioning_length_maps_to_context_length_exceeded() -> None:
    provider = build("anthropic", AnthropicConfig(), "key")
    exc = anthropic.BadRequestError(
        "prompt is too long: 250000 tokens > 200000 maximum",
        response=make_http_response(400),
        body=None,
    )
    patch_create(provider, "_client.messages.create", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected ContextLengthExceeded")
    except ContextLengthExceeded:
        pass
