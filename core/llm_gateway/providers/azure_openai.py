"""`kind: azure_openai` adapter (R3). Same wire format as `openai`; the route's `model` is the
Azure **deployment name**, passed to `model=` exactly like a model id (R3).

Doc: docs/llm/providers/azure_openai.md.
"""

import time
from dataclasses import dataclass

from openai import AsyncAzureOpenAI

from core.llm_gateway.config import AzureOpenAIConfig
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
class AzureOpenAIProvider:
    name: str
    _client: AsyncAzureOpenAI
    _health_deployment: str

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
        return await run_health_check(self._client, model=self._health_deployment)

    def map_error(self, exc: Exception) -> LLMError:
        return map_openai_error(exc, provider=self.name, model="unknown")


def build(name: str, config: AzureOpenAIConfig, api_key: str | None) -> AzureOpenAIProvider:
    client = AsyncAzureOpenAI(
        azure_endpoint=config.endpoint,
        api_version=config.api_version,
        api_key=api_key,
    )
    # Health-checks `config.model` (the deployment name) when set; there is no "list deployments"
    # call usable generically, so a provider without one falls back to a placeholder that can't
    # succeed against a real Azure resource - health() is still safe to call either way.
    return AzureOpenAIProvider(
        name=name, _client=client, _health_deployment=config.model or "health-check"
    )
