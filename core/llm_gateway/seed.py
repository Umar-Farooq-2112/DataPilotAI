"""`make seed-llm` (R6): loads `config/llm.yaml` into `llm_providers` and `model_routes`, moves any
key named by an env variable into the secrets store, and refuses to seed a route that still
contains a `<placeholder>` model (except for `fake`). Idempotent.

**Dependency note:** `config/llm.yaml` is parsed with the stdlib `json` module, not a YAML
library: adding `pyyaml` was attempted (`uv add pyyaml`) and denied by the permission system
(only `openai`, `anthropic`, `google-genai`, `httpx`, `jsonschema`, `pytest-recording` and `respx`
were pre-approved for this spec). JSON is a valid YAML subset — `docs/api/openapi.yaml` already
uses the same trick (see `tools/docs_check/_openapi.py`) — so `config/llm.example.yaml` is
committed as JSON-syntax content with a `.yaml` extension; it has no comments as a result,
documented instead in `docs/llm/interface.md` and `docs/runbooks/local-dev.md`.
"""

import asyncio
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select

from core.common.db import get_session_factory
from core.common.ids import new_id
from core.common.models import Tenant
from core.common.secrets import LocalFileSecretsStore, SecretsStore, validate_ref
from core.common.settings import get_settings
from core.llm_gateway.models import LlmProvider, ModelRoute

DEFAULT_CONFIG_PATH = Path("config/llm.yaml")
_PLACEHOLDER_RE = re.compile(r"<[^>]+>")


class SeedError(ValueError):
    """Raised when the config file is missing, malformed, or contains an unseedable placeholder."""


def _env_key_name(provider_name: str) -> str:
    return f"{provider_name.upper()}_API_KEY"


def _check_no_placeholders(routes: dict[str, list[dict[str, Any]]]) -> None:
    for tier, entries in routes.items():
        for entry in entries:
            model = entry.get("model", "")
            if entry.get("provider") == "fake":
                continue
            if _PLACEHOLDER_RE.search(str(model)):
                raise SeedError(
                    f"route '{tier}' has a placeholder model {model!r}; fill it in from the "
                    "provider's current model list before seeding"
                )


async def _default_tenant_id(session_factory: Any) -> str:
    async with session_factory() as session:
        tenant = (await session.execute(select(Tenant).limit(1))).scalars().first()
        if tenant is None:
            raise SeedError("no tenant exists; run `make bootstrap` first")
        return str(tenant.id)


async def seed_llm(
    config_path: Path = DEFAULT_CONFIG_PATH,
    *,
    secrets: SecretsStore | None = None,
) -> None:
    exists = await asyncio.to_thread(config_path.exists)
    if not exists:
        raise SeedError(
            f"{config_path} does not exist; copy config/llm.example.yaml and fill it in"
        )
    raw_text = await asyncio.to_thread(config_path.read_text, encoding="utf-8")
    try:
        data = json.loads(raw_text) or {}
    except json.JSONDecodeError as exc:
        raise SeedError(f"{config_path} is not valid (JSON-syntax YAML): {exc}") from exc
    providers: list[dict[str, Any]] = data.get("providers", [])
    routes: dict[str, list[dict[str, Any]]] = data.get("routes", {})
    _check_no_placeholders(routes)

    settings = get_settings()
    if secrets is None:
        secrets = LocalFileSecretsStore(
            settings.secrets_file, settings.secrets_master_key.get_secret_value()
        )

    session_factory = get_session_factory()
    tenant_id = await _default_tenant_id(session_factory)

    async with session_factory() as session:
        for entry in providers:
            name = entry["name"]
            kind = entry["kind"]
            api_key_ref = entry.get("api_key_ref")
            config = {k: v for k, v in entry.items() if k not in ("name", "kind", "api_key_ref")}

            if api_key_ref:
                validate_ref(api_key_ref)
                env_value = os.environ.get(_env_key_name(name))
                if env_value and not await secrets.exists(api_key_ref):
                    await secrets.put(api_key_ref, env_value)

            existing = (
                (
                    await session.execute(
                        select(LlmProvider).where(
                            LlmProvider.tenant_id == tenant_id, LlmProvider.name == name
                        )
                    )
                )
                .scalars()
                .first()
            )
            if existing is None:
                session.add(
                    LlmProvider(
                        id=new_id("llm"),
                        tenant_id=tenant_id,
                        name=name,
                        kind=kind,
                        config=config,
                        api_key_ref=api_key_ref,
                        enabled=True,
                    )
                )
            else:
                existing.kind = kind
                existing.config = config
                existing.api_key_ref = api_key_ref

        await session.execute(delete(ModelRoute).where(ModelRoute.tenant_id == tenant_id))
        for tier, entries in routes.items():
            for position, entry in enumerate(entries):
                session.add(
                    ModelRoute(
                        id=new_id("mr"),
                        tenant_id=tenant_id,
                        tier=tier,
                        position=position,
                        provider_name=entry["provider"],
                        model=entry["model"],
                        mode=entry.get("mode", "generate"),
                        capabilities_override=entry.get("capabilities_override"),
                    )
                )
        await session.commit()


def main() -> None:
    asyncio.run(seed_llm())


if __name__ == "__main__":
    main()
    sys.exit(0)
