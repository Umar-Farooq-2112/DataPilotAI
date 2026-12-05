"""Per-`kind` Pydantic config models validated from an `llm_providers.config` JSONB column (R2).

These models hold only non-secret configuration; `api_key_ref` lives on the row itself
(`llm_providers.api_key_ref`), never inside `config`, so it is never duplicated or accidentally
echoed back by the list endpoint.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class FakeConfig(BaseModel):
    """`kind: fake`. No configuration: it never calls the network."""


class OpenAIConfig(BaseModel):
    """`kind: openai`."""

    base_url: str | None = None
    model: str | None = None
    """Default model id this provider's health check calls; a route's own `model` is unaffected."""


class AzureOpenAIConfig(BaseModel):
    """`kind: azure_openai`. The route's `model` is the Azure **deployment name**."""

    endpoint: str
    api_version: str
    model: str | None = None
    """The deployment name this provider's health check calls; a route's own `model` is
    unaffected."""


class AnthropicConfig(BaseModel):
    """`kind: anthropic`."""

    model: str | None = None
    """Default model id this provider's health check calls; a route's own `model` is unaffected."""


class GeminiConfig(BaseModel):
    """`kind: gemini`."""

    model: str | None = None
    """Default model id this provider's health check calls; a route's own `model` is unaffected."""


class DeclaredCapabilities(BaseModel):
    """Overrides for a provider whose capabilities can't be discovered (R3)."""

    structured_output: Literal["native", "emulated", "none"] = "emulated"
    tool_calling: bool = False
    decide: bool = False
    max_context_tokens: int = 8192
    max_output_tokens: int = 2048


class OpenAICompatibleConfig(BaseModel):
    """`kind: openai_compatible`. Any server speaking the OpenAI chat API."""

    base_url: str
    model: str | None = None
    """The model id this provider's health check calls; a route's own `model` is unaffected."""
    capabilities: DeclaredCapabilities = Field(default_factory=DeclaredCapabilities)


class JevConfig(BaseModel):
    """`kind: jev`. Decision model only; see docs/llm/providers/jev.md (UNCONFIRMED fields)."""

    gateway: Literal["vercel", "cloudflare"]


PROVIDER_CONFIG_MODELS: dict[str, type[BaseModel]] = {
    "openai": OpenAIConfig,
    "azure_openai": AzureOpenAIConfig,
    "anthropic": AnthropicConfig,
    "gemini": GeminiConfig,
    "openai_compatible": OpenAICompatibleConfig,
    "jev": JevConfig,
    "fake": FakeConfig,
}


def validate_provider_config(kind: str, config: dict[str, Any]) -> BaseModel:
    model = PROVIDER_CONFIG_MODELS.get(kind)
    if model is None:
        raise UnknownProviderKind(kind)
    return model.model_validate(config)


class UnknownProviderKind(ValueError):
    def __init__(self, kind: str) -> None:
        super().__init__(f"unknown provider kind: {kind!r}")
        self.kind = kind
