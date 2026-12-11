"""Unit tests for `core/channels/mcp/synthesize.py` (SPEC-017 R1/R2/R3): the LLM-drafted-tool
path, exercised entirely through the `fake` LLM provider - no network, no database. Every
candidate's SQL still goes through the real `validate_sql`/`validate_write`, which is the thing
these tests are really pinning down (repair-on-failure, scope never widening, graceful
no-knowledge-map fallback)."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from core.channels.mcp import synthesize
from core.channels.models import ChannelEndpoint
from core.connectors.base import (
    ColumnSnapshot,
    PrimaryKeySnapshot,
    SchemaSnapshot,
    TableSnapshot,
)
from core.connectors.models import Connection
from core.llm_gateway.testing import use_fake_gateway
from core.llm_gateway.types import GenerateResponse, Usage

pytestmark = pytest.mark.usefixtures("base_env")


def _column(name: str, data_type: str = "text") -> ColumnSnapshot:
    return ColumnSnapshot(
        name=name,
        data_type=data_type,
        nullable=True,
        has_default=False,
        is_identity=False,
        is_generated=False,
    )


def _orders_table() -> TableSnapshot:
    return TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(
            _column("order_id", "integer"),
            _column("status", "text"),
        ),
        primary_key=PrimaryKeySnapshot(name="pk_orders", columns=("order_id",)),
    )


def _lines_table() -> TableSnapshot:
    return TableSnapshot(
        schema_name="public",
        name="order_lines",
        kind="table",
        columns=(_column("line_id", "integer"), _column("order_id", "integer"), _column("qty")),
        primary_key=PrimaryKeySnapshot(name="pk_lines", columns=("line_id",)),
    )


def _secret_table() -> TableSnapshot:
    """A table that exists in the connection's real schema but outside whatever scope a test
    gives `synthesize_tools` - used to prove a candidate naming it is rejected, never granted."""
    return TableSnapshot(
        schema_name="public",
        name="payroll",
        kind="table",
        columns=(_column("employee_id", "integer"), _column("salary", "numeric")),
        primary_key=PrimaryKeySnapshot(name="pk_payroll", columns=("employee_id",)),
    )


def _snapshot() -> SchemaSnapshot:
    tables = (_orders_table(), _lines_table(), _secret_table())
    return SchemaSnapshot(schemas=("public",), tables=tables)


class _FakeSnapshotRow:
    def __init__(self, snapshot: SchemaSnapshot) -> None:
        self.id = "snap_1"
        self.snapshot = snapshot.model_dump(mode="json")


def _connection() -> Connection:
    return Connection(
        id="conn_1",
        tenant_id="ten_1",
        project_id="prj_1",
        name="c1",
        engine="postgres",
        host="localhost",
        port=5432,
        database="d",
        read_secret_ref="secret://connections/conn_1/read",
        write_secret_ref="secret://connections/conn_1/write",
    )


@pytest.fixture(autouse=True)
def _patch_schema_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    row = _FakeSnapshotRow(_snapshot())

    async def _get_latest(session: object, connection_id: str) -> _FakeSnapshotRow:
        return row

    async def _create(session: object, secrets: object, connection: object) -> _FakeSnapshotRow:
        raise AssertionError("a snapshot already exists; create_schema_snapshot should not run")

    monkeypatch.setattr(synthesize.db_gateway, "get_latest_schema_snapshot", _get_latest)
    monkeypatch.setattr(synthesize.db_gateway, "create_schema_snapshot", _create)


@pytest.fixture(autouse=True)
def _patch_knowledge_map(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _load(session: object, connection_id: str, snapshot_id: str | None) -> None:
        return None

    monkeypatch.setattr(synthesize, "load_knowledge_map", _load)


def _endpoint(tool_names: list[str]) -> ChannelEndpoint:
    return ChannelEndpoint(
        id="ep_1",
        tenant_id="ten_1",
        project_id="prj_1",
        connection_id="conn_1",
        type="mcp",
        scope={"tables": ["public.orders"], "tools": [{"name": name} for name in tool_names]},
        token_hash="x",
        enabled=True,
    )


def _session() -> AsyncSession:
    return cast(AsyncSession, None)  # never touched: both its callers above are monkeypatched


def _generate_response(payload: dict[str, Any]) -> GenerateResponse:
    payload = {"message": "", **payload}
    return GenerateResponse(
        text=json.dumps(payload),
        parsed=None,
        tool_calls=[],
        finish_reason="stop",
        usage=Usage(input_tokens=10, output_tokens=10),
        provider="fake",
        model="fake-model",
        latency_ms=1,
    )


GOOD_TOOL = {
    "name": "get_order",
    "description": "Gets one order by id.",
    "kind": "read",
    "sql": "SELECT order_id, status FROM public.orders WHERE order_id = :id",
    "tables": ["public.orders"],
    # A JSON-encoded string, not a nested object: `RESPONSE_SCHEMA`'s wire contract (strict-mode
    # structured output can't declare an arbitrary/open object, see `synthesize.py`'s
    # `CandidateTool._parse_params_schema`).
    "params_schema": json.dumps(
        {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]}
    ),
    "write_policy": "always",
    "action": "add",
    "steps": "",
}


async def test_fully_valid_response_needs_no_repair() -> None:
    handle = use_fake_gateway()
    handle.fake.queue_generate(_generate_response({"tools": [GOOD_TOOL]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="find an order by id",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )

    assert result.failed == []
    assert [t.spec.name for t in result.tools] == ["get_order"]
    assert result.tools[0].spec.kind == "read"
    assert result.tables_used == ["public.orders"]
    assert len(handle.fake.call_log) == 1  # no repair call was needed


async def test_invalid_candidate_is_repaired_once_then_succeeds() -> None:
    handle = use_fake_gateway()
    bad_tool = {**GOOD_TOOL, "sql": "SELECT * FROM public.does_not_exist"}
    handle.fake.queue_generate(_generate_response({"tools": [bad_tool]}))
    handle.fake.queue_generate(_generate_response({"tools": [GOOD_TOOL]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="find an order by id",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )

    assert result.failed == []
    assert [t.spec.name for t in result.tools] == ["get_order"]
    assert len(handle.fake.call_log) == 2  # the initial attempt plus exactly one repair


async def test_candidate_that_never_validates_ends_up_failed_not_dropped() -> None:
    handle = use_fake_gateway()
    bad_tool = {**GOOD_TOOL, "sql": "SELECT * FROM public.does_not_exist"}
    for _ in range(10):  # comfortably more than the repair budget
        handle.fake.queue_generate(_generate_response({"tools": [bad_tool]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="find an order by id",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )

    assert result.tools == []
    assert len(result.failed) == 1
    assert result.failed[0].intent == "tool 'get_order'"
    assert "table_not_allowed" in result.failed[0].error


async def test_candidate_outside_given_tables_scope_is_rejected_not_expanded() -> None:
    handle = use_fake_gateway()
    out_of_scope_tool = {
        **GOOD_TOOL,
        "name": "get_salary",
        "sql": "SELECT employee_id, salary FROM public.payroll WHERE employee_id = :id",
        "tables": ["public.payroll"],
    }
    handle.fake.queue_generate(_generate_response({"tools": [out_of_scope_tool]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="look up someone's salary",
        tenant_id="ten_1",
        tables=["public.orders"],  # the user's own scope: payroll is deliberately excluded
        existing_endpoint=None,
    )

    assert result.tools == []
    assert "public.payroll" not in result.tables_used
    assert len(result.failed) == 1
    assert "table_not_allowed" in result.failed[0].error


async def test_degrades_gracefully_with_no_knowledge_map() -> None:
    # `_patch_knowledge_map` above already makes `load_knowledge_map` return `None`, matching a
    # connection that has never been analyzed (`core/channels/mcp/generator.py`'s own tested
    # fallback) -- this just confirms a normal draft still succeeds in that state.
    handle = use_fake_gateway()
    handle.fake.queue_generate(_generate_response({"tools": [GOOD_TOOL]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="find an order by id",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )

    assert result.failed == []
    assert len(result.tools) == 1


async def test_delete_action_removes_an_existing_tool() -> None:
    handle = use_fake_gateway()
    delete_candidate = {**GOOD_TOOL, "name": "list_categories", "action": "delete"}
    handle.fake.queue_generate(_generate_response({"tools": [delete_candidate]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="remove this tool: list_categories",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=_endpoint(["list_categories", "get_order"]),
    )

    assert result.deletions == ["list_categories"]
    assert result.tools == []
    assert result.failed == []


async def test_delete_action_on_a_nonexistent_tool_is_a_meaningful_failure_not_a_crash() -> None:
    handle = use_fake_gateway()
    delete_candidate = {**GOOD_TOOL, "name": "list_categories", "action": "delete"}
    handle.fake.queue_generate(_generate_response({"tools": [delete_candidate]}))

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="remove this tool: list_categories",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=_endpoint(["get_order"]),  # list_categories isn't actually on it
    )

    assert result.deletions == []
    assert len(result.failed) == 1
    assert "list_categories" in result.failed[0].error


async def test_empty_response_surfaces_the_models_own_message_instead_of_the_generic_fallback() -> (
    None
):
    """Reproduces the real gap found end to end: asking to "remove this tool: list_categories" on
    an endpoint that has no such tool (or asking for something that isn't a tool change at all,
    e.g. "change the rate limit", or just a question like "how many tools are here") made the
    model correctly return zero tools, but the caller only ever reported the generic, unhelpful
    "the model did not return any candidate tools" - hiding whatever the model actually said. That
    message is surfaced as `result.message` only, not also duplicated into `result.failed` - the
    model answered fine, nothing actually failed."""
    handle = use_fake_gateway()
    handle.fake.queue_generate(
        _generate_response(
            {"tools": [], "message": "Changing the rate limit isn't a tool; use endpoint settings."}
        )
    )

    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="change the rate limit to 10",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=_endpoint(["get_order"]),
    )

    assert result.failed == []
    assert result.message == "Changing the rate limit isn't a tool; use endpoint settings."


def _assert_strict_mode_compliant(schema: dict[str, Any]) -> None:
    """Every object node in a `"strict": true` structured-output schema must declare
    `additionalProperties: false` and list every one of its own `properties` keys in `required`
    -- Azure/OpenAI reject the whole request with a 400 otherwise, which `synthesize.py`'s
    `_call_llm` then degrades into "the model did not return any candidate tools", hiding a real
    integration bug (reproduced directly against a real Azure gpt-5-mini deployment: "Invalid
    schema for response_format 'response': ... 'additionalProperties' is required to be supplied
    and to be false")."""
    if schema.get("type") == "object":
        assert schema.get("additionalProperties") is False, schema
        properties = schema.get("properties", {})
        assert set(properties) == set(schema.get("required", [])), schema
        for value in properties.values():
            _assert_strict_mode_compliant(value)
    elif schema.get("type") == "array":
        _assert_strict_mode_compliant(schema["items"])


def test_response_schema_is_strict_mode_compliant() -> None:
    _assert_strict_mode_compliant(synthesize.RESPONSE_SCHEMA)


def _candidate_tool(*, params_schema: str) -> synthesize.CandidateTool:
    # `model_validate` (unlike the constructor) takes `Any`, matching what the wire payload
    # actually is before the `mode="before"` validator runs -- the field's own static type is
    # `dict[str, Any]` (its shape *after* validation), so the constructor itself correctly
    # rejects a bare `str` under `mypy --strict`.
    return synthesize.CandidateTool.model_validate(
        {"name": "t", "sql": "SELECT 1", "params_schema": params_schema}
    )


def test_candidate_tool_parses_params_schema_from_a_json_string() -> None:
    tool = _candidate_tool(
        params_schema=json.dumps({"type": "object", "properties": {"id": {"type": "integer"}}})
    )
    assert tool.params_schema == {"type": "object", "properties": {"id": {"type": "integer"}}}


def test_candidate_tool_defaults_an_empty_or_malformed_params_schema_string_to_empty() -> None:
    assert _candidate_tool(params_schema="").params_schema == {}
    assert _candidate_tool(params_schema="not json").params_schema == {}


def _multi_tool(child_ref_column: str = "order_id") -> dict[str, Any]:
    steps = [
        {"sql": "INSERT INTO public.orders (status) VALUES (:status)", "refs": {}},
        {
            "sql": "INSERT INTO public.order_lines (order_id, qty) VALUES (:oid, :qty)",
            "refs": {"oid": {"step": 1, "column": child_ref_column}},
        },
    ]
    return {
        "name": "place_order",
        "description": "Creates an order and its first line.",
        "kind": "write",
        "sql": "",
        "tables": ["public.orders", "public.order_lines"],
        "params_schema": json.dumps(
            {
                "type": "object",
                "properties": {"status": {"type": "string"}, "qty": {"type": "string"}},
                "required": ["status", "qty"],
            }
        ),
        "write_policy": "always",
        "action": "add",
        "steps": json.dumps(steps),
    }


async def _run_multi(tool: dict[str, Any], *, queued: int = 1) -> Any:
    handle = use_fake_gateway()
    for _ in range(queued):
        handle.fake.queue_generate(_generate_response({"tools": [tool]}))
    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="place an order with a line",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )
    return result, handle


async def test_multi_statement_candidate_becomes_tool_with_steps_and_effects() -> None:
    result, handle = await _run_multi(_multi_tool())

    assert result.failed == []
    spec = result.tools[0].spec
    assert len(spec.steps) == 2
    assert spec.steps[1].refs["oid"].column == "order_id"
    assert spec.effects is not None
    assert spec.effects.multi_statement and spec.effects.kinds == ("insert",)
    assert spec.tables == ("public.order_lines", "public.orders")
    assert len(handle.fake.call_log) == 1


async def test_candidate_with_bad_ref_lands_in_failed_with_statement_number() -> None:
    result, _ = await _run_multi(_multi_tool(child_ref_column="status"), queued=10)

    assert result.tools == []
    assert "invalid_step_reference" in result.failed[0].error
    assert "statement 2" in result.failed[0].error


def test_response_schema_requires_steps_and_candidate_parses_it() -> None:
    item = synthesize.RESPONSE_SCHEMA["properties"]["tools"]["items"]
    assert item["properties"]["steps"] == {"type": "string"}
    assert "steps" in item["required"]
    parse = synthesize.CandidateTool.model_validate
    assert parse({"name": "t", "steps": "not json"}).steps == []
    assert parse({"name": "t", "steps": ""}).steps == []
    one = json.dumps([{"sql": "DELETE FROM a WHERE id = :id"}])
    assert parse({"name": "t", "steps": one}).steps[0].sql.startswith("DELETE")


@pytest.mark.parametrize(
    "bad_steps",
    [[{"sql": ""}], [{"sql": "DELETE FROM public.orders WHERE order_id = :id", "returning": "x"}]],
)
async def test_malformed_step_fails_only_its_own_candidate(bad_steps: list[dict[str, Any]]) -> None:
    handle = use_fake_gateway()
    bad = {**_multi_tool(), "steps": json.dumps(bad_steps)}
    for _ in range(10):
        handle.fake.queue_generate(_generate_response({"tools": [GOOD_TOOL, bad]}))
    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="x",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=None,
    )
    assert [t.spec.name for t in result.tools] == ["get_order"]
    assert len(result.failed) == 1 and "steps" in result.failed[0].error


async def test_malformed_steps_are_ignored_for_read_and_delete_candidates() -> None:
    junk = json.dumps([{"sql": ""}])
    handle = use_fake_gateway()
    delete = {**GOOD_TOOL, "name": "old_tool", "action": "delete", "steps": junk}
    handle.fake.queue_generate(
        _generate_response({"tools": [{**GOOD_TOOL, "steps": junk}, delete]})
    )
    result = await synthesize.synthesize_tools(
        _session(),
        handle.gateway,
        connection=_connection(),
        prompt="x",
        tenant_id="ten_1",
        tables=None,
        existing_endpoint=_endpoint(["old_tool"]),
    )
    assert [t.spec.name for t in result.tools] == ["get_order"]
    assert result.deletions == ["old_tool"] and result.failed == []
    assert len(handle.fake.call_log) == 1


def test_table_summary_shows_every_column_types_and_foreign_keys() -> None:
    from core.connectors.base import ForeignKeySnapshot

    parent = TableSnapshot(
        schema_name="public",
        name="customers",
        kind="table",
        columns=(_column("customer_id", "integer"), _column("api_secret_token", "text")),
        primary_key=PrimaryKeySnapshot(name="pk_c", columns=("customer_id",)),
    )
    child = TableSnapshot(
        schema_name="public",
        name="orders",
        kind="table",
        columns=(_column("order_id", "integer"), _column("customer_id", "integer")),
        primary_key=PrimaryKeySnapshot(name="pk_o", columns=("order_id",)),
        foreign_keys=(
            ForeignKeySnapshot(
                name="fk",
                columns=("customer_id",),
                referenced_schema="public",
                referenced_table="customers",
                referenced_columns=("customer_id",),
                on_delete="cascade",
            ),
        ),
    )
    text = synthesize._table_summary([parent, child], knowledge_map=None)
    assert "api_secret_token" in text and "integer" in text
    assert "customer_id -> public.customers(customer_id)" in text
    assert "public.orders.customer_id -> public.customers.customer_id" in text


def test_v3_prompts_are_the_ones_loaded() -> None:
    first = synthesize._build_prompt(
        request="x", tables=[_orders_table()], knowledge_map=None, existing_endpoint=None
    )
    repair = synthesize._build_repair_prompt(
        request="x", tables=[_orders_table()], errors={"t": ("c", "m")}
    )
    for text in (first, repair):
        assert "Never refuse or return an empty list" in text
        assert "Never set or describe the tool's effects" not in text


def test_free_text_write_policy_is_coerced_not_a_crash() -> None:
    from core.channels.mcp.synthesize import CandidateTool

    assert CandidateTool(name="t", write_policy="read_only").write_policy == "always"
    assert CandidateTool(name="t", write_policy="auto").write_policy == "auto"
    policy = CandidateTool(name="t", write_policy="auto_if_rows_under:50").write_policy
    assert policy == "auto_if_rows_under:50"
