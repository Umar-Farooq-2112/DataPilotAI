"""`kind: openai_compatible` adapter (R3): any server speaking the OpenAI chat API (Ollama, vLLM,
LM Studio, OpenRouter, ...). Capabilities can't be discovered, so they are declared in config.

Doc: docs/llm/providers/openai_compatible.md.
"""

import time
from dataclasses import dataclass

from openai import AsyncOpenAI

from core.llm_gateway.config import OpenAICompatibleConfig
from core.llm_gateway.errors import LLMError
from core.llm_gateway.provider import ModelCapabilities, ProviderHealth
from core.llm_gateway.providers._openai_shared import (
    map_openai_error,
    parse_generate_response,
    request_kwargs,
    run_health_check,
    unsupported_decide,
)
from core.llm_gateway.types import DecideRequest, DecideResponse, GenerateRequest, GenerateResponse


@dataclass
class OpenAICompatibleProvider:
    name: str
    _client: AsyncOpenAI
    _declared: ModelCapabilities
    _health_model: str

    def capabilities(self, model: str) -> ModelCapabilities:
        return self._declared

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        start = time.monotonic()
        try:
            completion = await self._client.chat.completions.create(
                **request_kwargs(
                    req, model=req.model, structured_output=self._declared.structured_output
                ),
                timeout=req.timeout_s,
            )
        except Exception as exc:
            raise map_openai_error(exc, provider=self.name, model=req.model) from exc
        return parse_generate_response(completion, provider=self.name, model=req.model, start=start)

    async def decide(self, req: DecideRequest) -> DecideResponse:
        # Chat-completions-shaped servers have no native decision endpoint; `decide` tiers route
        # to this kind only via `mode: structured_generate`, handled by the gateway itself.
        return await unsupported_decide(req, provider=self.name, model=req.model)

    async def health(self) -> ProviderHealth:
        return await run_health_check(self._client, model=self._health_model)

    def map_error(self, exc: Exception) -> LLMError:
        return map_openai_error(exc, provider=self.name, model="unknown")


def build(
    name: str, config: OpenAICompatibleConfig, api_key: str | None
) -> OpenAICompatibleProvider:
    client = AsyncOpenAI(api_key=api_key or "not-needed", base_url=config.base_url)
    declared = ModelCapabilities(
        generate=True,
        decide=False,  # no chat-completions-shaped server implements a native decide endpoint
        structured_output=config.capabilities.structured_output,
        tool_calling=config.capabilities.tool_calling,
        streaming=False,
        prompt_caching=False,
        max_context_tokens=config.capabilities.max_context_tokens,
        max_output_tokens=config.capabilities.max_output_tokens,
    )
    return OpenAICompatibleProvider(
        name=name, _client=client, _declared=declared, _health_model=config.model or "health-check"
    )
