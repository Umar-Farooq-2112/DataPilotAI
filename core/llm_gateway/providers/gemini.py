"""`kind: gemini` adapter (R3). The only place this file's SDK (`google-genai`) is imported.

Doc: docs/llm/providers/gemini.md (doc URLs, date checked, request mapping, error table, quirks).
Field names below were confirmed against the installed `google-genai` SDK's Pydantic models
(`types.Content`, `types.Part`, `types.GenerateContentConfig`, ...), not only the web docs: the
raw-JSON-Schema fields are `parameters_json_schema` (tools) and `response_json_schema` (structured
output), not `parameters`/`response_schema`, which expect the SDK's own `Schema` type.
"""

import time
from dataclasses import dataclass

from google import genai
from google.genai import errors, types

from core.llm_gateway.config import GeminiConfig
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

_FINISH_REASON_MAP: dict[str, str] = {
    "STOP": "stop",
    "MAX_TOKENS": "length",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "LANGUAGE": "content_filter",
    "BLOCKLIST": "content_filter",
    "SPII": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "MALFORMED_FUNCTION_CALL": "error",
}

_CONTEXT_LENGTH_HINTS = ("token", "context", "too long", "exceeds")


def _message_to_content(message: Message) -> types.Content:
    # Gemini has only "user" and "model" roles (R3); a tool result continues the user turn as a
    # functionResponse part, matching the SDK's convenience constructor.
    role = "model" if message.role == "assistant" else "user"
    parts: list[types.Part] = []
    for part in message.content:
        if isinstance(part, TextPart):
            parts.append(types.Part(text=part.text))
        elif isinstance(part, ToolCallPart):
            parts.append(
                types.Part(function_call=types.FunctionCall(name=part.name, args=part.arguments))
            )
        elif isinstance(part, ToolResultPart):
            parts.append(
                types.Part(
                    function_response=types.FunctionResponse(
                        name=part.tool_call_id, response={"content": part.content}
                    )
                )
            )
    return types.Content(role=role, parts=parts)


def build_contents(req: GenerateRequest) -> list[types.Content]:
    return [
        _message_to_content(m)
        for m in req.messages
        if m.role != "system"  # folded into system_instruction instead
    ]


def build_system_instruction(req: GenerateRequest) -> str | None:
    parts = [req.system] if req.system else []
    for m in req.messages:
        if m.role == "system":
            parts.extend(p.text for p in m.content if isinstance(p, TextPart))
    return "\n".join(parts) if parts else None


def build_config(req: GenerateRequest, *, structured_output: str) -> types.GenerateContentConfig:
    config = types.GenerateContentConfig(
        system_instruction=build_system_instruction(req),
        max_output_tokens=req.max_output_tokens,
    )
    if req.temperature is not None:
        config.temperature = req.temperature
    if req.stop:
        config.stop_sequences = req.stop
    if req.tools:
        config.tools = [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=tool.name,
                        description=tool.description,
                        parameters_json_schema=tool.parameters,
                    )
                    for tool in req.tools
                ]
            )
        ]
    if req.response_schema is not None and structured_output == "native":
        config.response_mime_type = "application/json"
        config.response_json_schema = req.response_schema
    return config


def parse_generate_response(
    response: types.GenerateContentResponse, *, provider: str, model: str, start: float
) -> GenerateResponse:
    candidate = response.candidates[0] if response.candidates else None
    text_parts: list[str] = []
    tool_calls: list[ToolCallPart] = []
    if candidate and candidate.content and candidate.content.parts:
        for i, part in enumerate(candidate.content.parts):
            if part.text:
                text_parts.append(part.text)
            if part.function_call:
                tool_calls.append(
                    ToolCallPart(
                        id=part.function_call.id or f"call_{i}",
                        name=part.function_call.name or "",
                        arguments=dict(part.function_call.args or {}),
                    )
                )
    # `types.FinishReason` is a str subclass whose value IS the bare word ("STOP", ...); `str()`
    # would instead give the enum's repr-ish "FinishReason.STOP" and never match this table.
    raw_finish_reason = candidate.finish_reason if candidate else None
    finish_reason = _FINISH_REASON_MAP.get(raw_finish_reason or "STOP", "stop")
    if tool_calls:
        finish_reason = "tool_calls"
    usage = response.usage_metadata
    return GenerateResponse(
        text="\n".join(text_parts) if text_parts else None,
        parsed=None,
        tool_calls=tool_calls,
        finish_reason=finish_reason,  # type: ignore[arg-type]
        usage=Usage(
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=(usage.candidates_token_count or 0) if usage else 0,
            cached_input_tokens=(usage.cached_content_token_count or 0) if usage else 0,
            reasoning_tokens=(usage.thoughts_token_count or 0) if usage else 0,
        ),
        provider=provider,
        model=model,
        latency_ms=int((time.monotonic() - start) * 1000),
        provider_request_id=response.response_id,
    )


def map_gemini_error(exc: Exception, *, provider: str, model: str) -> LLMError:
    message = _sanitize(exc)
    if isinstance(exc, errors.ClientError):
        code = exc.code
        if code in (401, 403):
            return AuthError(message, provider=provider, model=model)
        if code == 429:
            return RateLimited(message, provider=provider, model=model)
        if code == 400:
            raw = str(exc).lower()
            if any(hint in raw for hint in _CONTEXT_LENGTH_HINTS):
                return ContextLengthExceeded(message, provider=provider, model=model)
            return InvalidRequest(message, provider=provider, model=model)
        return ProviderError(message, provider=provider, model=model)
    if isinstance(exc, errors.ServerError):
        return Unavailable(message, provider=provider, model=model)
    if isinstance(exc, TimeoutError):
        return Timeout(message, provider=provider, model=model)
    if isinstance(exc, errors.APIError):
        return ProviderError(message, provider=provider, model=model)
    return ProviderError(message, provider=provider, model=model)


def _sanitize(exc: Exception) -> str:
    status = getattr(exc, "status", None) or getattr(exc, "code", None)
    return f"{type(exc).__name__}" + (f" (HTTP {status})" if status else "")


@dataclass
class GeminiProvider:
    name: str
    _client: genai.Client
    _health_model: str = "gemini-2.5-flash"

    def capabilities(self, model: str) -> ModelCapabilities:
        return ModelCapabilities(
            generate=True,
            decide=False,
            structured_output="native",
            tool_calling=True,
            streaming=False,
            prompt_caching=True,
            max_context_tokens=1_000_000,
            max_output_tokens=8_192,
        )

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        start = time.monotonic()
        structured_output = self.capabilities(req.model).structured_output
        try:
            response = await self._client.aio.models.generate_content(
                model=req.model,
                contents=build_contents(req),
                config=build_config(req, structured_output=structured_output),
            )
        except Exception as exc:
            raise map_gemini_error(exc, provider=self.name, model=req.model) from exc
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
            await self._client.aio.models.generate_content(
                model=self._health_model,
                contents=[types.Content(role="user", parts=[types.Part(text="ping")])],
                config=types.GenerateContentConfig(max_output_tokens=1),
            )
            return ProviderHealth(ok=True, latency_ms=int((time.monotonic() - start) * 1000))
        except Exception as exc:  # noqa: BLE001 - health must never raise
            return ProviderHealth(
                ok=False,
                latency_ms=int((time.monotonic() - start) * 1000),
                detail=_sanitize(exc),
            )

    def map_error(self, exc: Exception) -> LLMError:
        return map_gemini_error(exc, provider=self.name, model="unknown")


def build(name: str, config: GeminiConfig, api_key: str | None) -> GeminiProvider:
    return GeminiProvider(
        name=name,
        _client=genai.Client(api_key=api_key),
        _health_model=config.model or "gemini-2.5-flash",
    )
