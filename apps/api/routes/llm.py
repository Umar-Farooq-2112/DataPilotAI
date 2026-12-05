"""LLM provider/route/price settings and a one-click test call (R7): docs/api/endpoints/llm.md."""

import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import current_tenant_id, require_admin
from core.common.audit import record_audit
from core.common.db import session_scope
from core.common.ids import new_id
from core.common.secrets import SecretsStore, validate_ref
from core.llm_gateway import get_gateway
from core.llm_gateway.config import PROVIDER_CONFIG_MODELS, validate_provider_config
from core.llm_gateway.models import CostEntry, LlmProvider, ModelPrice, ModelRoute
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart

router = APIRouter(prefix="/v1/llm", tags=["llm"])

# A provider's name becomes a secret reference (`secret://llm/<name>`, see put_provider below),
# so it's constrained to that reference format's charset up front with a clear 400 - otherwise an
# invalid name (spaces, uppercase, ...) reaches `validate_ref` and surfaces as an opaque 500.
PROVIDER_NAME_RE = re.compile(r"^[a-z0-9_-]+$")

TIERS: tuple[str, ...] = ("small", "mid", "top", "decide")
# Only these provider kinds ever expose a native `decide` capability (R3); used to validate routes
# without building a live adapter (which would need secrets access) during a config save.
NATIVE_DECIDE_KINDS = frozenset({"jev", "fake"})


def _secrets() -> SecretsStore:
    from core.common.secrets import LocalFileSecretsStore
    from core.common.settings import get_settings

    settings = get_settings()
    return LocalFileSecretsStore(
        settings.secrets_file, settings.secrets_master_key.get_secret_value()
    )


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


class HealthOut(BaseModel):
    ok: bool
    checked_at: datetime
    detail: str | None = None


class ProviderOut(BaseModel):
    name: str
    kind: str
    config: dict[str, Any]
    has_key: bool
    enabled: bool
    last_health: HealthOut | None = None


class ProviderIn(BaseModel):
    kind: str
    config: dict[str, Any] = {}
    api_key: str | None = None
    enabled: bool = True


def _provider_out(row: LlmProvider) -> ProviderOut:
    last_health = None
    if row.last_health_checked_at is not None:
        last_health = HealthOut(
            ok=bool(row.last_health_ok),
            checked_at=row.last_health_checked_at,
            detail=row.last_health_detail,
        )
    return ProviderOut(
        name=row.name,
        kind=row.kind,
        config=row.config,
        has_key=row.api_key_ref is not None,
        enabled=row.enabled,
        last_health=last_health,
    )


@router.get("/providers", response_model=list[ProviderOut], dependencies=[Depends(require_admin)])
async def list_providers(
    tenant_id: Annotated[str, Depends(current_tenant_id)],
) -> list[ProviderOut]:
    async with session_scope() as session:
        rows = (
            (await session.execute(select(LlmProvider).where(LlmProvider.tenant_id == tenant_id)))
            .scalars()
            .all()
        )
    return [_provider_out(row) for row in rows]


@router.put("/providers/{name}", response_model=ProviderOut, dependencies=[Depends(require_admin)])
async def put_provider(
    name: str, body: ProviderIn, tenant_id: Annotated[str, Depends(current_tenant_id)]
) -> ProviderOut:
    if not PROVIDER_NAME_RE.match(name):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "name must contain only lowercase letters, numbers, underscores or hyphens "
            "(no spaces or uppercase letters)",
        )
    if body.kind not in PROVIDER_CONFIG_MODELS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown provider kind: {body.kind!r}")
    try:
        validate_provider_config(body.kind, body.config)
    except Exception as exc:  # noqa: BLE001 - surfaced as a 400 to the caller
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

    api_key_ref = f"secret://llm/{name}"
    async with session_scope() as session:
        row = (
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
        if row is None:
            row = LlmProvider(
                id=new_id("llm"),
                tenant_id=tenant_id,
                name=name,
                kind=body.kind,
                config=body.config,
                enabled=body.enabled,
            )
            session.add(row)
        else:
            row.kind = body.kind
            row.config = body.config
            row.enabled = body.enabled
        if body.api_key:
            validate_ref(api_key_ref)
            await _secrets().put(api_key_ref, body.api_key)
            row.api_key_ref = api_key_ref
        await record_audit(
            session,
            actor="system:api",
            action="llm_provider.put",
            subject_type="llm_provider",
            subject_id=name,
            details={"kind": body.kind, "enabled": body.enabled},
        )
        await session.commit()
        out = _provider_out(row)
    get_gateway().invalidate_routes(tenant_id)
    return out


@router.delete("/providers/{name}", status_code=204, dependencies=[Depends(require_admin)])
async def delete_provider(name: str, tenant_id: Annotated[str, Depends(current_tenant_id)]) -> None:
    async with session_scope() as session:
        row = (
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
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no provider named {name!r}")
        if row.api_key_ref:
            await _secrets().delete(row.api_key_ref)
        await session.delete(row)
        await record_audit(
            session,
            actor="system:api",
            action="llm_provider.delete",
            subject_type="llm_provider",
            subject_id=name,
            details={},
        )
        await session.commit()
    get_gateway().invalidate_routes(tenant_id)


@router.post(
    "/providers/{name}/health", response_model=HealthOut, dependencies=[Depends(require_admin)]
)
async def check_provider_health(
    name: str, tenant_id: Annotated[str, Depends(current_tenant_id)]
) -> HealthOut:
    from core.llm_gateway.registry import build_provider

    async with session_scope() as session:
        row = (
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
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"no provider named {name!r}")
        provider = await build_provider(row, _secrets())
        result = await provider.health()
        checked_at = datetime.now(row.created_at.tzinfo)
        row.last_health_ok = result.ok
        row.last_health_checked_at = checked_at
        row.last_health_detail = result.detail
        await record_audit(
            session,
            actor="system:api",
            action="llm_provider.health",
            subject_type="llm_provider",
            subject_id=name,
            details={"ok": result.ok},
        )
        await session.commit()
    return HealthOut(ok=result.ok, checked_at=checked_at, detail=result.detail)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


class RouteEntry(BaseModel):
    provider: str
    model: str
    mode: Literal["generate", "structured_generate", "decide"] = "generate"
    capabilities_override: dict[str, Any] | None = None


RoutesBody = dict[str, list[RouteEntry]]


@router.get("/routes", response_model=RoutesBody, dependencies=[Depends(require_admin)])
async def get_routes(tenant_id: Annotated[str, Depends(current_tenant_id)]) -> RoutesBody:
    async with session_scope() as session:
        rows = (
            (
                await session.execute(
                    select(ModelRoute)
                    .where(ModelRoute.tenant_id == tenant_id)
                    .order_by(ModelRoute.tier, ModelRoute.position)
                )
            )
            .scalars()
            .all()
        )
    out: RoutesBody = {tier: [] for tier in TIERS}
    for row in rows:
        out.setdefault(row.tier, []).append(
            RouteEntry(
                provider=row.provider_name,
                model=row.model,
                mode=row.mode,  # type: ignore[arg-type]
                capabilities_override=row.capabilities_override,
            )
        )
    return out


async def _provider_kinds(session: AsyncSession, tenant_id: str) -> dict[str, str]:
    rows = (
        (await session.execute(select(LlmProvider).where(LlmProvider.tenant_id == tenant_id)))
        .scalars()
        .all()
    )
    return {row.name: row.kind for row in rows}


@router.put("/routes", response_model=RoutesBody, dependencies=[Depends(require_admin)])
async def put_routes(
    body: RoutesBody, tenant_id: Annotated[str, Depends(current_tenant_id)]
) -> RoutesBody:
    async with session_scope() as session:
        kinds = await _provider_kinds(session, tenant_id)
        for tier, entries in body.items():
            if tier not in TIERS:
                raise HTTPException(status.HTTP_400_BAD_REQUEST, f"unknown tier: {tier!r}")
            for entry in entries:
                if entry.provider not in kinds:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        f"route refers to unknown provider {entry.provider!r}",
                    )
                if tier == "decide" and entry.mode != "structured_generate":
                    if kinds[entry.provider] not in NATIVE_DECIDE_KINDS:
                        raise HTTPException(
                            status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"provider {entry.provider!r} ({kinds[entry.provider]}) has no native "
                            "decide capability; use mode=structured_generate",
                        )

        await session.execute(delete(ModelRoute).where(ModelRoute.tenant_id == tenant_id))
        for tier, entries in body.items():
            for position, entry in enumerate(entries):
                session.add(
                    ModelRoute(
                        id=new_id("mr"),
                        tenant_id=tenant_id,
                        tier=tier,
                        position=position,
                        provider_name=entry.provider,
                        model=entry.model,
                        mode=entry.mode,
                        capabilities_override=entry.capabilities_override,
                    )
                )
        await record_audit(
            session,
            actor="system:api",
            action="llm_routes.put",
            subject_type="model_routes",
            subject_id=tenant_id,
            details={"tiers": list(body.keys())},
        )
        await session.commit()
    get_gateway().invalidate_routes(tenant_id)
    return await get_routes(tenant_id)


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------


class PriceOut(BaseModel):
    provider_kind: str
    model: str
    input_per_mtok: float
    output_per_mtok: float
    cached_input_per_mtok: float
    effective_from: datetime


class PriceIn(BaseModel):
    provider_kind: str
    model: str
    input_per_mtok: float
    output_per_mtok: float
    cached_input_per_mtok: float
    effective_from: datetime


@router.get("/prices", response_model=list[PriceOut], dependencies=[Depends(require_admin)])
async def list_prices(tenant_id: Annotated[str, Depends(current_tenant_id)]) -> list[PriceOut]:
    async with session_scope() as session:
        rows = (
            (await session.execute(select(ModelPrice).where(ModelPrice.tenant_id == tenant_id)))
            .scalars()
            .all()
        )
    return [
        PriceOut(
            provider_kind=r.provider_kind,
            model=r.model,
            input_per_mtok=float(r.input_per_mtok),
            output_per_mtok=float(r.output_per_mtok),
            cached_input_per_mtok=float(r.cached_input_per_mtok),
            effective_from=r.effective_from,
        )
        for r in rows
    ]


@router.put("/prices", response_model=list[PriceOut], dependencies=[Depends(require_admin)])
async def put_prices(
    body: list[PriceIn], tenant_id: Annotated[str, Depends(current_tenant_id)]
) -> list[PriceOut]:
    async with session_scope() as session:
        for entry in body:
            row = (
                (
                    await session.execute(
                        select(ModelPrice).where(
                            ModelPrice.tenant_id == tenant_id,
                            ModelPrice.provider_kind == entry.provider_kind,
                            ModelPrice.model == entry.model,
                            ModelPrice.effective_from == entry.effective_from,
                        )
                    )
                )
                .scalars()
                .first()
            )
            if row is None:
                session.add(
                    ModelPrice(
                        id=new_id("mp"),
                        tenant_id=tenant_id,
                        provider_kind=entry.provider_kind,
                        model=entry.model,
                        input_per_mtok=entry.input_per_mtok,
                        output_per_mtok=entry.output_per_mtok,
                        cached_input_per_mtok=entry.cached_input_per_mtok,
                        effective_from=entry.effective_from,
                    )
                )
            else:
                row.input_per_mtok = entry.input_per_mtok
                row.output_per_mtok = entry.output_per_mtok
                row.cached_input_per_mtok = entry.cached_input_per_mtok
        await record_audit(
            session,
            actor="system:api",
            action="llm_prices.put",
            subject_type="model_prices",
            subject_id=tenant_id,
            details={"count": len(body)},
        )
        await session.commit()
    return await list_prices(tenant_id)


# ---------------------------------------------------------------------------
# Test
# ---------------------------------------------------------------------------


class TestRequest(BaseModel):
    tier: Literal["small", "mid", "top"]
    prompt: str


class AttemptOut(BaseModel):
    provider: str
    model: str
    status: str
    error_class: str | None
    usd: float


class TestResponse(BaseModel):
    text: str | None
    usage_input_tokens: int
    usage_output_tokens: int
    usd: float
    provider: str
    model: str
    latency_ms: int
    attempts: list[AttemptOut]


@router.post("/test", response_model=TestResponse, dependencies=[Depends(require_admin)])
async def test_tier(
    body: TestRequest, tenant_id: Annotated[str, Depends(current_tenant_id)]
) -> TestResponse:
    test_id = uuid.uuid4().hex
    purpose = f"admin_test.{test_id}"
    req = GenerateRequest(
        model="",
        messages=[Message(role="user", content=[TextPart(text=body.prompt)])],
        context=CallContext(tenant_id=tenant_id, purpose=purpose),
    )
    try:
        resp = await get_gateway().generate(body.tier, req)
    except Exception as exc:  # noqa: BLE001 - surfaced with the attempts made so far
        async with session_scope() as session:
            attempts = await _attempts_for(session, tenant_id, purpose)
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            detail={"message": str(exc), "attempts": [a.model_dump() for a in attempts]},
        ) from exc

    async with session_scope() as session:
        attempts = await _attempts_for(session, tenant_id, purpose)
    usd = sum(a.usd for a in attempts)
    return TestResponse(
        text=resp.text,
        usage_input_tokens=resp.usage.input_tokens,
        usage_output_tokens=resp.usage.output_tokens,
        usd=usd,
        provider=resp.provider,
        model=resp.model,
        latency_ms=resp.latency_ms,
        attempts=attempts,
    )


async def _attempts_for(session: AsyncSession, tenant_id: str, purpose: str) -> list[AttemptOut]:
    rows = (
        (
            await session.execute(
                select(CostEntry)
                .where(CostEntry.tenant_id == tenant_id, CostEntry.purpose == purpose)
                .order_by(CostEntry.created_at)
            )
        )
        .scalars()
        .all()
    )
    return [
        AttemptOut(
            provider=r.provider,
            model=r.model,
            status=r.status,
            error_class=r.error_class,
            usd=float(r.usd),
        )
        for r in rows
    ]
