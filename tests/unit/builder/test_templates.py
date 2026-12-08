"""Unit tests for `core/builder/templates/*` (SPEC-011 R3): `applies`/`generate`/`score` are pure
and exercised directly; `evidence` is exercised against `FakeExecutor`. No PII column ever appears
in a generated spec's outputs or `ai_step` inputs (R3/AC1)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from core.builder.knowledge_map import (
    ColumnMeaning,
    KnowledgeMap,
    RuleInfo,
    TableMeaning,
    TrendInfo,
)
from core.builder.templates import TEMPLATES
from core.builder.templates.daily_summary import TEMPLATE as daily_summary
from core.builder.templates.entity_list_tool import TEMPLATE as entity_list_tool
from core.builder.templates.entity_lookup_tool import TEMPLATE as entity_lookup_tool
from core.builder.templates.new_records_digest import TEMPLATE as new_records_digest
from core.builder.templates.rule_violation_watch import TEMPLATE as rule_violation_watch
from core.builder.templates.status_update_tool import TEMPLATE as status_update_tool
from core.builder.templates.stuck_status_followup import TEMPLATE as stuck_status_followup
from core.workflows.validate import validate
from tests.unit.builder.conftest import FakeExecutor


def _km_orders(*, with_rule: bool = True, pii: bool = True) -> KnowledgeMap:
    columns = [
        ColumnMeaning("public.orders", "customer_email", "", "email", pii, 0.9),
        ColumnMeaning("public.orders", "total", "", "money", False, 0.9),
        ColumnMeaning("public.orders", "status", "", "status", False, 0.9),
        ColumnMeaning("public.orders", "order_id", "", "id", False, 0.9),
    ]
    rules = {}
    if with_rule:
        rules["public.orders"] = [
            RuleInfo(
                table="public.orders",
                type="allowed_values",
                columns=["status"],
                params={"values": ["pending", "shipped", "completed"]},
                soft=False,
                confidence=0.95,
                support=1000,
                violation_rate=0.0,
                approximate=False,
            )
        ]
    return KnowledgeMap(
        connection_id="conn_1",
        snapshot_id="snap_1",
        tables={
            "public.orders": TableMeaning("public.orders", "Orders", "fact", 0.9, item_id="ki_1")
        },
        columns={"public.orders": columns},
        rules=rules,
        trends={"public.orders": TrendInfo("public.orders", "created_at", False)},
        primary_keys={"public.orders": ("order_id",)},
        writable_tables=frozenset({"public.orders"}),
    )


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


async def _validate_spec(template: Any, spec: dict[str, Any]) -> None:
    from core.builder.spec_helpers import sql_validation_workflow

    if template.kind == "mcp_tool":
        wrapped = sql_validation_workflow(spec["sql"], {}, statement_kind=spec["statement_kind"])
        report = await validate(wrapped)
    else:
        report = await validate(spec)
    assert report.valid, report.errors


def test_daily_summary_applies_and_generates_valid_spec() -> None:
    km = _km_orders()
    matches = daily_summary.applies(km)
    assert matches
    executor = FakeExecutor(rows_queue=[[[3, 150.0]]])
    evidence = _run(daily_summary.evidence(matches[0], executor))
    spec = daily_summary.generate(matches[0], evidence)
    _run(_validate_spec(daily_summary, spec))
    score = daily_summary.score(matches[0], evidence, km)
    assert 0.0 <= score.total <= 1.0


def test_new_records_digest_select_excludes_pii_columns() -> None:
    km = _km_orders(pii=True)
    matches = new_records_digest.applies(km)
    executor = FakeExecutor(rows_queue=[[[5]]])
    evidence = _run(new_records_digest.evidence(matches[0], executor))
    spec = new_records_digest.generate(matches[0], evidence)
    sql = spec["nodes"][0]["config"]["sql"]
    assert "customer_email" not in sql
    _run(_validate_spec(new_records_digest, spec))


def test_stuck_status_followup_notify_only_without_explicit_followup_status() -> None:
    km = _km_orders()
    matches = stuck_status_followup.applies(km)
    assert matches
    match = matches[0]
    executor = FakeExecutor(rows_queue=[[[3]], [[100]]])
    evidence = _run(stuck_status_followup.evidence(match, executor))
    spec = stuck_status_followup.generate(match, evidence)
    node_types = [n["type"] for n in spec["nodes"]]
    assert "db_write" not in node_types  # no explicit "follow up" status in allowed_values
    _run(_validate_spec(stuck_status_followup, spec))


def test_stuck_status_followup_writes_only_when_followup_status_present() -> None:
    km = _km_orders()
    km.rules["public.orders"][0] = RuleInfo(
        table="public.orders",
        type="allowed_values",
        columns=["status"],
        params={"values": ["pending", "needs_followup", "completed"]},
        soft=False,
        confidence=0.95,
        support=1000,
        violation_rate=0.0,
        approximate=False,
    )
    matches = stuck_status_followup.applies(km)
    match = next(m for m in matches if m.extra["followup_status"] == "needs_followup")
    evidence = {"stuck_count": 3, "total": 100, "days": 7, "approximate": False}
    spec = stuck_status_followup.generate(match, evidence)
    write_nodes = [n for n in spec["nodes"] if n["type"] == "db_write"]
    assert write_nodes
    assert write_nodes[0]["config"]["approval"] != "auto"
    _run(_validate_spec(stuck_status_followup, spec))


def test_rule_violation_watch_builds_count_query_for_not_null() -> None:
    km = _km_orders(with_rule=False)
    km.rules["public.orders"] = [
        RuleInfo(
            table="public.orders",
            type="not_null",
            columns=["order_id"],
            params={},
            soft=False,
            confidence=0.9,
            support=1000,
            violation_rate=0.0,
            approximate=False,
        )
    ]
    matches = rule_violation_watch.applies(km)
    assert matches
    executor = FakeExecutor(rows_queue=[[[7]]])
    evidence = _run(rule_violation_watch.evidence(matches[0], executor))
    assert evidence["violations"] == 7
    spec = rule_violation_watch.generate(matches[0], evidence)
    _run(_validate_spec(rule_violation_watch, spec))


def test_entity_lookup_tool_excludes_pii_and_uses_primary_key() -> None:
    km = _km_orders()
    matches = entity_lookup_tool.applies(km)
    assert matches
    executor = FakeExecutor(rows_queue=[[[42]]])
    evidence = _run(entity_lookup_tool.evidence(matches[0], executor))
    spec = entity_lookup_tool.generate(matches[0], evidence)
    assert "customer_email" not in spec["output_columns"]
    assert "order_id" in spec["sql"]
    _run(_validate_spec(entity_lookup_tool, spec))


def test_entity_list_tool_filters_stay_optional_after_normalization() -> None:
    """Real bug (found by the WS7 ablation eval, fixed in `normalize_params_schema`): this
    template deliberately never declares `required` since its filter columns are optional
    (`col = :col OR :col IS NULL`) - normalizing its spec must not turn every filter mandatory."""
    from core.channels.mcp.tool_spec import normalize_params_schema

    km = _km_orders()
    matches = entity_list_tool.applies(km)
    assert matches
    executor = FakeExecutor(rows_queue=[[[10]]])
    evidence = _run(entity_list_tool.evidence(matches[0], executor))
    spec = entity_list_tool.generate(matches[0], evidence)
    assert "required" not in spec["params_schema"]  # the template itself declares none
    normalized = normalize_params_schema(spec["params_schema"])
    assert normalized["required"] == []
    _run(_validate_spec(entity_list_tool, spec))


def test_status_update_tool_always_requires_approval() -> None:
    km = _km_orders()
    matches = status_update_tool.applies(km)
    assert matches
    evidence = {"row_count": 10, "approximate": False}
    spec = status_update_tool.generate(matches[0], evidence)
    assert spec["requires_approval"] is True
    assert spec["statement_kind"] == "update"
    _run(_validate_spec(status_update_tool, spec))


@pytest.mark.parametrize("template", TEMPLATES, ids=lambda t: t.id)
def test_every_template_has_a_unique_id_and_valid_kind(template: Any) -> None:
    assert template.id
    assert template.kind in ("agent", "mcp_tool", "workflow")


def test_template_ids_are_unique() -> None:
    ids = [t.id for t in TEMPLATES]
    assert len(ids) == len(set(ids)) == 10
