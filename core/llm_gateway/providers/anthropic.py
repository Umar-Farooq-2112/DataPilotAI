"""`kind: anthropic` adapter (R3). The only place this file's SDK (`anthropic`) is imported.

Doc: docs/llm/providers/anthropic.md (doc URLs, date checked, request mapping, error table, quirks).
Anthropic has no native JSON-schema response mode as of the date checked, so `structured_output`
defaults to `"emulated"`: the gateway instructs and extracts/validates, this adapter never looks
at `req.response_schema`.
"""

import time
from dataclasses import dataclass
from typing import Any

import anthropic
from anthropic import AsyncAnthropic

from core.llm_gateway.config import AnthropicConfig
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
    TextPart,
    ToolCallPart,
    ToolResultPart,
    Usage,
)

_STOP_REASON_MAP: dict[str, str] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
}

_CONTEXT_LENGTH_HINTS = ("too long", "maximum context", "context_length", "max_tokens")


def _content_blocks(message: Message) -> list[dict[str, object]]:
    blocks: list[dict[str, object]] = []
    for part in message.content:
        if isinstance(part, TextPart):
            blocks.append({"type": "text", "text": part.text})
        elif isinstance(part, ToolCallPart):
            blocks.append(
                {"type": "tool_use", "id": part.id, "name": part.name, "input": part.arguments}
            )
        elif isinstance(part, ToolResultPart):
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": part.tool_call_id,
                    "content": part.content,
                    "is_error": part.is_error,
                }
            )
    return blocks


def build_system_and_messages(req: GenerateRequest) -> tuple[str | None, list[dict[str, object]]]:
    """Anthropic has only `user`/`assistant` roles: `system` messages fold into the top-level
    `system` string, and `tool` (tool-result) messages become `user` turns (R3)."""
    system_parts = [req.system] if req.system else []
    messages: list[dict[str, object]] = []
    for message in req.messages:
        if message.role == "system":
            text = "\n".join(p.text for p in message.content if isinstance(p, TextPart))
            if text:
                system_parts.append(text)
            continue
        role = "assistant" if message.role == "assistant" else "user"
        messages.append({"role": role, "content": _content_blocks(message)})
    return ("\n".join(system_parts) if system_parts else None), messages


_TOOL_CHOICE_MAP: dict[str, dict[str, object]] = {
    "auto": {"type": "auto"},
    "none": {"type": "none"},
    "required": {"type": "any"},
}


def build_tools(req: GenerateRequest) -> list[dict[str, object]]:
    return [
        {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}
        for tool in req.tools
    ]


def parse_generate_response(
    response: "anthropic.types.Message", *, provider: str, model: str, start: float
) -> GenerateResponse:
    text_parts: list[str] = []
    tool_calls: list[ToolCallPart] = []
    for block in response.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "tool_use":
            tool_calls.append(
                ToolCallPart(id=block.id, name=block.name, arguments=dict(block.input or {}))
            )
    finish_reason = _STOP_REASON_MAP.get(response.stop_reason or "end_turn", "stop")
    if tool_calls:
        finish_reason = "tool_calls"
    usage = response.usage
    return GenerateResponse(
        text="\n".join(text_parts) if text_parts else None,
        parsed=None,
        tool_calls=tool_calls,
        finish_reason=finish_reason,  # type: ignore[arg-type]
        usage=Usage(
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
            reasoning_tokens=0,
        ),
        provider=provider,
        model=model,
        latency_ms=int((time.monotonic() - start) * 1000),
        provider_request_id=response.id,
    )


def map_anthropic_error(exc: Exception, *, provider: str, model: str) -> LLMError:
    message = _sanitize(exc)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return AuthError(message, provider=provider, model=model)
    if isinstance(exc, anthropic.RateLimitError):
        return RateLimited(message, provider=provider, model=model, retry_after_s=_retry_after(exc))
    if isinstance(exc, anthropic.APITimeoutError):
        return Timeout(message, provider=provider, model=model)
    if isinstance(exc, anthropic.APIConnectionError):
        return Unavailable(message, provider=provider, model=model)
    if isinstance(exc, anthropic.BadRequestError):
        raw = str(exc).lower()
        if any(hint in raw for hint in _CONTEXT_LENGTH_HINTS):
            return ContextLengthExceeded(message, provider=provider, model=model)
        return InvalidRequest(message, provider=provider, model=model)
    if isinstance(exc, anthropic.InternalServerError):
        return Unavailable(message, provider=provider, model=model)
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code == 529:  # overloaded_error: transient capacity, not a hard failure
            return Unavailable(message, provider=provider, model=model)
        return ProviderError(message, provider=provider, model=model)
    return ProviderError(message, provider=provider, model=model)


def _retry_after(exc: anthropic.RateLimitError) -> float | None:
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
    status = getattr(exc, "status_code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


@dataclass
class AnthropicProvider:
    name: str
    _client: AsyncAnthropic
    _health_model: str = "claude-haiku-4-5"

    def capabilities(self, model: str) -> ModelCapabilities:
        return ModelCapabilities(
            generate=True,
            decide=False,
            structured_output="emulated",
            tool_calling=True,
            streaming=False,
            prompt_caching=True,
            max_context_tokens=200_000,
            max_output_tokens=8_192,
        )

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        start = time.monotonic()
        system, messages = build_system_and_messages(req)
        kwargs: dict[str, Any] = {
            "model": req.model,
            "messages": messages,
            "max_tokens": req.max_output_tokens,
        }
        if system:
            kwargs["system"] = system
        if req.temperature is not None:
            kwargs["temperature"] = req.temperature
        if req.stop:
            kwargs["stop_sequences"] = req.stop
        if req.tools:
            kwargs["tools"] = build_tools(req)
            kwargs["tool_choice"] = _TOOL_CHOICE_MAP[req.tool_choice]
        try:
            response = await self._client.messages.create(**kwargs, timeout=req.timeout_s)
        except Exception as exc:
            raise map_anthropic_error(exc, provider=self.name, model=req.model) from exc
        return parse_generate_response(response, provider=self.name, model=req.model, start=start)

    async def decide(self, req: DecideRequest) -> DecideResponse:
        raise UnsupportedCapability(
            "text-only provider: decide is handled by the gateway as a structured generate",
            provider=self.name,
            model=req.model,
        )

    async def health(self) -> ProviderHealth:
        start = time.monotonic()
        try:
            await self._client.messages.create(
                model=self._health_model,
                max_tokens=1,
                messages=[{"role": "user", "content": "ping"}],
            )
            return ProviderHealth(ok=True, latency_ms=int((time.monotonic() - start) * 1000))
        except Exception as exc:  # noqa: BLE001 - health must never raise
            return ProviderHealth(
                ok=False,
                latency_ms=int((time.monotonic() - start) * 1000),
                detail=_sanitize(exc),
            )

    def map_error(self, exc: Exception) -> LLMError:
        return map_anthropic_error(exc, provider=self.name, model="unknown")


def build(name: str, config: AnthropicConfig, api_key: str | None) -> AnthropicProvider:
    return AnthropicProvider(
        name=name,
        _client=AsyncAnthropic(api_key=api_key),
        _health_model=config.model or "claude-haiku-4-5",
    )
