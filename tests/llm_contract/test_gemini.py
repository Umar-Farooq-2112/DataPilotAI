"""Contract suite, `gemini` (R18). Doc: docs/llm/providers/gemini.md."""

from google.genai import errors, types

from core.llm_gateway.config import GeminiConfig
from core.llm_gateway.errors import AuthError, ContextLengthExceeded, RateLimited, Unavailable
from core.llm_gateway.providers.gemini import build
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from tests.llm_contract._doubles import patch_create


def _req(**overrides: object) -> GenerateRequest:
    defaults: dict[str, object] = dict(
        model="gemini-test",
        messages=[Message(role="user", content=[TextPart(text="hello")])],
        context=CallContext(tenant_id="t", purpose="p"),
    )
    defaults.update(overrides)
    return GenerateRequest(**defaults)  # type: ignore[arg-type]


def _response(finish_reason: str = "STOP", **overrides: object) -> types.GenerateContentResponse:
    defaults: dict[str, object] = dict(
        candidates=[
            types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text="hi there")]),
                finish_reason=types.FinishReason(finish_reason),
                index=0,
            )
        ],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=10, candidates_token_count=4, cached_content_token_count=2
        ),
        response_id="resp_1",
    )
    defaults.update(overrides)
    return types.GenerateContentResponse(**defaults)  # type: ignore[arg-type]


async def test_generate_returns_text_and_usage_with_cached_tokens() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    patch_create(provider, "_client.aio.models.generate_content", result=_response())
    resp = await provider.generate(_req())
    assert resp.text == "hi there"
    assert resp.usage.input_tokens == 10
    assert resp.usage.cached_input_tokens == 2
    assert resp.finish_reason == "stop"


async def test_max_tokens_finish_reason_maps_to_length() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    patch_create(
        provider,
        "_client.aio.models.generate_content",
        result=_response(finish_reason="MAX_TOKENS"),
    )
    resp = await provider.generate(_req(max_output_tokens=4))
    assert resp.finish_reason == "length"


async def test_safety_finish_reason_maps_to_content_filtered() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    patch_create(
        provider, "_client.aio.models.generate_content", result=_response(finish_reason="SAFETY")
    )
    resp = await provider.generate(_req())
    assert resp.finish_reason == "content_filter"


async def test_auth_error_maps() -> None:
    provider = build("gemini", GeminiConfig(), "bad")
    exc = errors.ClientError(401, {"error": {"message": "bad key", "status": "UNAUTHENTICATED"}})
    patch_create(provider, "_client.aio.models.generate_content", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected AuthError")
    except AuthError:
        pass


async def test_rate_limit_maps() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    exc = errors.ClientError(
        429, {"error": {"message": "rate limited", "status": "RESOURCE_EXHAUSTED"}}
    )
    patch_create(provider, "_client.aio.models.generate_content", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected RateLimited")
    except RateLimited:
        pass


async def test_server_error_maps_to_unavailable() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    exc = errors.ServerError(503, {"error": {"message": "overloaded"}})
    patch_create(provider, "_client.aio.models.generate_content", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected Unavailable")
    except Unavailable:
        pass


async def test_context_length_hint_in_400_message_maps() -> None:
    provider = build("gemini", GeminiConfig(), "key")
    exc = errors.ClientError(
        400,
        {
            "error": {
                "message": "request exceeds the maximum number of tokens",
                "status": "INVALID_ARGUMENT",
            }
        },
    )
    patch_create(provider, "_client.aio.models.generate_content", raises=exc)
    try:
        await provider.generate(_req())
        raise AssertionError("expected ContextLengthExceeded")
    except ContextLengthExceeded:
        pass
