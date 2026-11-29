"""The `ModelProvider` protocol every adapter implements (R1).

Only `core/llm_gateway/providers/*` modules import a model SDK (import-linter enforced); this
module and everything that depends on it stays SDK-free.
"""

from typing import Literal, Protocol

from pydantic import BaseModel

from core.llm_gateway.errors import LLMError
from core.llm_gateway.types import DecideRequest, DecideResponse, GenerateRequest, GenerateResponse


class ModelCapabilities(BaseModel):
    generate: bool
    decide: bool
    structured_output: Literal["native", "emulated", "none"]
    tool_calling: bool
    streaming: bool  # reserved; stream() is added in v2
    prompt_caching: bool
    max_context_tokens: int
    max_output_tokens: int


class ProviderHealth(BaseModel):
    ok: bool
    latency_ms: int | None = None
    detail: str | None = None


class ModelProvider(Protocol):
    name: str  # "openai", "azure_openai", "anthropic", "gemini", ...

    def capabilities(self, model: str) -> ModelCapabilities: ...

    async def generate(self, req: GenerateRequest) -> GenerateResponse: ...

    async def decide(self, req: DecideRequest) -> DecideResponse:
        """Raise UnsupportedCapability if the model isn't a decision model."""
        ...

    async def health(self) -> ProviderHealth: ...

    def map_error(self, exc: Exception) -> LLMError:
        """Provider error -> the taxonomy in core.llm_gateway.errors."""
        ...
