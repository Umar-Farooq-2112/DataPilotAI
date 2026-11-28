import pytest

from core.common.tenancy import (
    NoTenantContext,
    current_tenant_id,
    get_tenant_id,
    tenant_context,
    tenant_select,
)
from core.connectors.models import Connection


def test_get_tenant_id_raises_when_unset() -> None:
    assert current_tenant_id.get() is None
    with pytest.raises(NoTenantContext):
        get_tenant_id()


def test_tenant_context_sets_and_resets() -> None:
    assert current_tenant_id.get() is None
    with tenant_context("ten_abc"):
        assert get_tenant_id() == "ten_abc"
    assert current_tenant_id.get() is None


def test_tenant_select_raises_without_context() -> None:
    with pytest.raises(NoTenantContext):
        tenant_select(Connection)


def test_tenant_select_filters_by_current_tenant() -> None:
    with tenant_context("ten_abc"):
        stmt = tenant_select(Connection)
    compiled = str(stmt.compile(compile_kwargs={"literal_binds": True}))
    assert "ten_abc" in compiled
    assert "tenant_id" in compiled
