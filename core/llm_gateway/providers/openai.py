"""`kind: openai` adapter (R3). The only place this file's SDK (`openai`) is imported for this kind.

Doc: docs/llm/providers/openai.md (doc URLs, date checked, request mapping, error table, quirks).
"""

import time
from dataclasses import dataclass

from openai import AsyncOpenAI

from core.llm_gateway.config import OpenAIConfig
from core.llm_gateway.errors import LLMError
from core.llm_gateway.provider import ModelCapabilities, ProviderHealth
from core.llm_gateway.providers._openai_shared import (
    default_capabilities,
    map_openai_error,
    parse_generate_response,
    request_kwargs,
    run_health_check,
    unsupported_decide,
)
from core.llm_gateway.types import DecideRequest, DecideResponse, GenerateRequest, GenerateResponse


@dataclass
class OpenAIProvider:
    name: str
    _client: AsyncOpenAI
    _health_model: str = "gpt-4o-mini"

    def capabilities(self, model: str) -> ModelCapabilities:
        return default_capabilities(structured_output="native")

    async def generate(self, req: GenerateRequest) -> GenerateResponse:
        start = time.monotonic()
        structured_output = self.capabilities(req.model).structured_output
        try:
            completion = await self._client.chat.completions.create(
                **request_kwargs(req, model=req.model, structured_output=structured_output),
                timeout=req.timeout_s,
            )
        except Exception as exc:
            raise map_openai_error(exc, provider=self.name, model=req.model) from exc
        return parse_generate_response(completion, provider=self.name, model=req.model, start=start)

    async def decide(self, req: DecideRequest) -> DecideResponse:
        return await unsupported_decide(req, provider=self.name, model=req.model)

    async def health(self) -> ProviderHealth:
        return await run_health_check(self._client, model=self._health_model)

    def map_error(self, exc: Exception) -> LLMError:
        return map_openai_error(exc, provider=self.name, model="unknown")


def build(name: str, config: OpenAIConfig, api_key: str | None) -> OpenAIProvider:
    client = AsyncOpenAI(api_key=api_key, base_url=config.base_url)
    return OpenAIProvider(name=name, _client=client, _health_model=config.model or "gpt-4o-mini")
