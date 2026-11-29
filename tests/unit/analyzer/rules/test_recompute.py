"""Unit tests for `core/analyzer/rules/recompute.py` (SPEC-008 R10 AC9): invalid params are
rejected before any query runs, and unsupported shapes raise clearly rather than silently
miscomputing."""

from __future__ import annotations

from typing import Any

import pytest

from core.analyzer.rules.models import InvalidRuleParams
from core.analyzer.rules.recompute import UnsupportedRecompute, recompute_evidence
from core.connectors.base import ResultSet
from tests.unit.analyzer.conftest import make_settings


class _NeverCalledExecutor:
    async def run_select(
        self, sql: str, params: dict[str, Any], *, max_rows: int, timeout_s: int
    ) -> ResultSet:  # pragma: no cover
        raise AssertionError("should not be called: params validation must fail first")


async def test_invalid_params_rejected_before_any_query() -> None:
    with pytest.raises(InvalidRuleParams):
        await recompute_evidence(
            _NeverCalledExecutor(),
            make_settings(),
            rule_type="range",
            table="public.order_items",
            columns=["quantity"],
            params={},  # range needs at least one of min/max
            estimated_rows=1000,
        )


async def test_cross_table_column_comparison_unsupported() -> None:
    with pytest.raises(UnsupportedRecompute):
        await recompute_evidence(
            _NeverCalledExecutor(),
            make_settings(),
            rule_type="column_comparison",
            table="public.refunds",
            columns=["amount"],
            params={
                "left": {"table": "public.refunds", "column": "amount"},
                "op": "<=",
                "right": {"table": "public.payments", "column": "amount"},
            },
            estimated_rows=1000,
        )


async def test_unknown_rule_type_unsupported() -> None:
    with pytest.raises(InvalidRuleParams):
        await recompute_evidence(
            _NeverCalledExecutor(),
            make_settings(),
            rule_type="not_a_type",  # type: ignore[arg-type]
            table="public.orders",
            columns=["status"],
            params={},
            estimated_rows=1000,
        )
