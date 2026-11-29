"""Per-kind provider config models (R2): validated from an `llm_providers.config` JSONB column."""

import pytest
from pydantic import ValidationError

from core.llm_gateway.config import (
    AzureOpenAIConfig,
    JevConfig,
    OpenAICompatibleConfig,
    UnknownProviderKind,
    validate_provider_config,
)
from core.llm_gateway.registry import REGISTERED_PROVIDER_KINDS

EXPECTED_KINDS = {
    "openai",
    "azure_openai",
    "anthropic",
    "gemini",
    "openai_compatible",
    "jev",
    "fake",
}


def test_all_seven_kinds_are_registered() -> None:
    assert set(REGISTERED_PROVIDER_KINDS) == EXPECTED_KINDS


def test_azure_requires_endpoint_and_api_version() -> None:
    config = validate_provider_config(
        "azure_openai", {"endpoint": "https://r.openai.azure.com", "api_version": "2024-10-21"}
    )
    assert isinstance(config, AzureOpenAIConfig)
    with pytest.raises(ValidationError):
        AzureOpenAIConfig.model_validate({"endpoint": "https://r.openai.azure.com"})


def test_jev_gateway_is_constrained_to_known_values() -> None:
    JevConfig.model_validate({"gateway": "vercel"})
    JevConfig.model_validate({"gateway": "cloudflare"})
    with pytest.raises(ValidationError):
        JevConfig.model_validate({"gateway": "aws"})


def test_openai_compatible_capabilities_default_conservative() -> None:
    config = OpenAICompatibleConfig.model_validate({"base_url": "http://localhost:11434/v1"})
    assert config.capabilities.structured_output == "emulated"
    assert config.capabilities.tool_calling is False


def test_unknown_kind_raises() -> None:
    with pytest.raises(UnknownProviderKind):
        validate_provider_config("made_up_kind", {})


def test_fake_needs_no_config() -> None:
    validate_provider_config("fake", {})
