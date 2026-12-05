"""Shared Chat Completions wire mapping for `openai`, `azure_openai` and `openai_compatible` (R3).

All three speak the same `openai` Python SDK surface (`AsyncOpenAI` / `AsyncAzureOpenAI`, or
`AsyncOpenAI` pointed at a third-party `base_url`), so the request/response mapping and error
mapping live here once. Docs: docs/llm/providers/openai.md, azure_openai.md, openai_compatible.md
(doc URLs, date checked, quirks).
"""

import time
from typing import Any

import openai
from openai import AsyncOpenAI

from core.llm_gateway.errors import (
    AuthError,
    ContextLengthExceeded,
    InvalidRequest,
    LLMError,
    ProviderError,
    RateLimited,
    Timeout,
    Unavailable,
    UnsupportedCapability,
)
from core.llm_gateway.provider import ModelCapabilities, ProviderHealth
from core.llm_gateway.types import (
    DecideRequest,
    DecideResponse,
    GenerateRequest,
    GenerateResponse,
    Message,
    ToolCallPart,
    Usage,
)

_FINISH_REASON_MAP: dict[str, str] = {
    "stop": "stop",
    "length": "length",
    "tool_calls": "tool_calls",
    "function_call": "tool_calls",  # legacy name, same meaning
    "content_filter": "content_filter",
}


def _message_to_openai(message: Message) -> dict[str, Any]:
    if message.role == "tool":
        result_part = next((p for p in message.content if p.type == "tool_result"), None)
        if result_part is None:
            return {"role": "tool", "content": "", "tool_call_id": ""}
        return {
            "role": "tool",
            "content": result_part.content,
            "tool_call_id": result_part.tool_call_id,
        }
    if message.role == "assistant":
        text_parts = [p.text for p in message.content if p.type == "text"]
        tool_calls = [p for p in message.content if p.type == "tool_call"]
        out: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts) or None}
        if tool_calls:
            out["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {"name": tc.name, "arguments": _dumps(tc.arguments)},
                }
                for tc in tool_calls
                if isinstance(tc, ToolCallPart)
            ]
        return out
    text = "\n".join(p.text for p in message.content if p.type == "text")
    return {"role": message.role, "content": text}


def _dumps(value: dict[str, Any]) -> str:
    import json

    return json.dumps(value)


def build_messages(req: GenerateRequest) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    if req.system:
        messages.append({"role": "system", "content": req.system})
    messages.extend(_message_to_openai(m) for m in req.messages)
    return messages


def build_tools(req: GenerateRequest) -> list[dict[str, Any]] | openai.NotGiven:
    if not req.tools:
        return openai.NOT_GIVEN
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            },
        }
        for tool in req.tools
    ]


def build_response_format(
    req: GenerateRequest, *, structured_output: str
) -> dict[str, Any] | openai.NotGiven:
    if req.response_schema is None or structured_output != "native":
        return openai.NOT_GIVEN
    # `req.response_schema` already satisfies strict mode by the time it reaches here: the gateway
    # (`core.llm_gateway.gateway.ModelGateway.generate`) normalizes it through `make_strict` first,
    # using that same normalized schema for the post-call validation too - not repeated here, so
    # there's exactly one place a hand-written schema gets tightened for strict mode.
    return {
        "type": "json_schema",
        "json_schema": {"name": "response", "schema": req.response_schema, "strict": True},
    }


def request_kwargs(req: GenerateRequest, *, model: str, structured_output: str) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": build_messages(req),
        "max_completion_tokens": req.max_output_tokens,
    }
    if req.temperature is not None:
        kwargs["temperature"] = req.temperature
    if req.stop:
        kwargs["stop"] = req.stop
    tools = build_tools(req)
    if tools is not openai.NOT_GIVEN:
        kwargs["tools"] = tools
        kwargs["tool_choice"] = req.tool_choice
    response_format = build_response_format(req, structured_output=structured_output)
    if response_format is not openai.NOT_GIVEN:
        kwargs["response_format"] = response_format
    return kwargs


def parse_generate_response(
    completion: Any, *, provider: str, model: str, start: float
) -> GenerateResponse:
    choice = completion.choices[0]
    message = choice.message
    tool_calls: list[ToolCallPart] = []
    for tc in getattr(message, "tool_calls", None) or []:
        import json

        try:
            arguments = json.loads(tc.function.arguments)
        except (ValueError, TypeError):
            arguments = {}
        tool_calls.append(ToolCallPart(id=tc.id, name=tc.function.name, arguments=arguments))

    usage = completion.usage
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    completion_details = getattr(usage, "completion_tokens_details", None)
    finish_reason = _FINISH_REASON_MAP.get(choice.finish_reason, "stop")
    if tool_calls:
        finish_reason = "tool_calls"
    return GenerateResponse(
        text=message.content,
        parsed=None,
        tool_calls=tool_calls,
        finish_reason=finish_reason,  # type: ignore[arg-type]
        usage=Usage(
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
            cached_input_tokens=getattr(prompt_details, "cached_tokens", 0) or 0,
            reasoning_tokens=getattr(completion_details, "reasoning_tokens", 0) or 0,
        ),
        provider=provider,
        model=model,
        latency_ms=int((time.monotonic() - start) * 1000),
        provider_request_id=completion.id,
    )


def map_openai_error(exc: Exception, *, provider: str, model: str) -> LLMError:
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return AuthError(_sanitize(exc), provider=provider, model=model)
    if isinstance(exc, openai.RateLimitError):
        retry_after = _retry_after(exc)
        return RateLimited(
            _sanitize(exc), provider=provider, model=model, retry_after_s=retry_after
        )
    if isinstance(exc, openai.APITimeoutError):
        return Timeout(_sanitize(exc), provider=provider, model=model)
    if isinstance(exc, openai.APIConnectionError):
        return Unavailable(_sanitize(exc), provider=provider, model=model)
    if isinstance(exc, openai.BadRequestError):
        code = _error_code(exc)
        if code == "context_length_exceeded":
            return ContextLengthExceeded(_sanitize(exc), provider=provider, model=model)
        return InvalidRequest(_sanitize(exc), provider=provider, model=model)
    if isinstance(exc, openai.InternalServerError):
        return Unavailable(_sanitize(exc), provider=provider, model=model)
    if isinstance(exc, openai.APIStatusError):
        return ProviderError(_sanitize(exc), provider=provider, model=model)
    return ProviderError(_sanitize(exc), provider=provider, model=model)


def _error_code(exc: openai.APIStatusError) -> str | None:
    body = getattr(exc, "body", None)
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            code = error.get("code")
            return str(code) if code is not None else None
    return None


def _retry_after(exc: openai.RateLimitError) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None) if response is not None else None
    if not headers:
        return None
    value = headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _sanitize(exc: Exception) -> str:
    """A short, key-free, prompt-free message: just the exception class and HTTP status."""
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


async def unsupported_decide(req: DecideRequest, *, provider: str, model: str) -> DecideResponse:
    raise UnsupportedCapability(
        "text-only provider: decide is handled by the gateway as a structured generate",
        provider=provider,
        model=model,
    )


async def run_health_check(client: AsyncOpenAI, *, model: str) -> ProviderHealth:
    start = time.monotonic()
    try:
        await client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "ping"}],
            # A reasoning model (o1/o3/gpt-5-*) spends completion tokens on hidden reasoning
            # before any visible output, so `max_completion_tokens=1` 400s with
            # "Could not finish the message ... model output limit was reached" even on a
            # perfectly healthy connection. 16 is enough headroom for that while staying cheap.
            max_completion_tokens=16,
        )
        return ProviderHealth(ok=True, latency_ms=int((time.monotonic() - start) * 1000))
    except Exception as exc:  # noqa: BLE001 - health must never raise
        return ProviderHealth(
            ok=False,
            latency_ms=int((time.monotonic() - start) * 1000),
            detail=_sanitize(exc) if isinstance(exc, openai.APIError) else type(exc).__name__,
        )


def default_capabilities(*, structured_output: str = "native") -> ModelCapabilities:
    return ModelCapabilities(
        generate=True,
        decide=False,
        structured_output=structured_output,  # type: ignore[arg-type]
        tool_calling=True,
        streaming=False,
        prompt_caching=True,
        max_context_tokens=128_000,
        max_output_tokens=16_384,
    )
