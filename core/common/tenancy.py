"""Tenancy context: `current_tenant_id`, `get_tenant_id`, `tenant_select` (R6).

Row-level security is not enabled yet (v2 — see docs/architecture/data-model.md); this contextvar
plus `tenant_select` is the only tenant isolation in v1, so every query over tenant-scoped data
must go through `tenant_select` rather than querying a model directly.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

from sqlalchemy import Select, select

from core.common.models import TenantMixin

current_tenant_id: ContextVar[str | None] = ContextVar("current_tenant_id", default=None)


class NoTenantContext(RuntimeError):
    """Raised by get_tenant_id() when no tenant context has been set."""


def get_tenant_id() -> str:
    tenant_id = current_tenant_id.get()
    if tenant_id is None:
        raise NoTenantContext("no tenant context is set")
    return tenant_id


def tenant_select[ModelT: TenantMixin](model: type[ModelT]) -> Select[ModelT]:
    tenant_id = get_tenant_id()
    return select(model).where(model.tenant_id == tenant_id)


@contextmanager
def tenant_context(tenant_id: str) -> Iterator[None]:
    """Sets current_tenant_id for the duration of the block (used by middleware and the worker)."""
    token: Token[str | None] = current_tenant_id.set(tenant_id)
    try:
        yield
    finally:
        current_tenant_id.reset(token)
