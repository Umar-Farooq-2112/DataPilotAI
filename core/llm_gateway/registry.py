"""The provider-kind registry (R2): every registered `kind` must have docs/llm/providers/<kind>.md.

`build_provider` resolves a `kind` string to its adapter module **dynamically**
(`importlib.import_module`), not with a static `import` statement: this keeps `core.llm_gateway`
itself free of any edge to a provider SDK in the static import graph, so the import-linter
contract "model SDKs only in core.llm_gateway.providers" holds without needing per-adapter
exceptions, while still letting the gateway build any adapter by its `kind`.
"""

import importlib
from typing import Protocol

from core.common.secrets import SecretsStore
from core.llm_gateway.config import PROVIDER_CONFIG_MODELS, UnknownProviderKind
from core.llm_gateway.models import LlmProvider
from core.llm_gateway.provider import ModelProvider

REGISTERED_PROVIDER_KINDS: list[str] = list(PROVIDER_CONFIG_MODELS)

# Each providers/<kind>.py module must define a module-level `build(name, config, api_key) ->
# ModelProvider` function. `kind == module name` for every shipped provider (R3).
_MODULE_NAME_OVERRIDES: dict[str, str] = {}


class ProviderBuilder(Protocol):
    def __call__(self, name: str, config: object, api_key: str | None) -> ModelProvider: ...


def _provider_module_name(kind: str) -> str:
    return _MODULE_NAME_OVERRIDES.get(kind, kind)


async def build_provider(row: LlmProvider, secrets: SecretsStore) -> ModelProvider:
    if row.kind not in PROVIDER_CONFIG_MODELS:
        raise UnknownProviderKind(row.kind)
    config_model = PROVIDER_CONFIG_MODELS[row.kind]
    config = config_model.model_validate(row.config)

    api_key: str | None = None
    if row.api_key_ref:
        api_key = (await secrets.get(row.api_key_ref)).reveal()

    module = importlib.import_module(
        f"core.llm_gateway.providers.{_provider_module_name(row.kind)}"
    )
    builder: ProviderBuilder = module.build
    return builder(row.name, config, api_key)
