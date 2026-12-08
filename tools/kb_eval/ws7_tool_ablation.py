"""WS7 baseline (research upgrade track): a small (6-task), single-tool-call 3-arm ablation over
the Datapilot Store, per the WS7 primer's owner-delegated decision (2026-12-08) and
`docs/research/RESEARCH_PLAN.md` section 4.

Arms (same tool catalog, same SQL, same tables in every arm - only what the model is shown, and
what the executed `params_schema` enforces, varies):
  A: bare tool name + parameter types only (no description anywhere).
  B: A + map-derived descriptions (table/column meanings from the real, already-analyzed
     knowledge map for this connection).
  C: B + a rule-derived parameter constraint (an `enum` on `update_order_status`'s `new_status`).

Every tool's SQL and execution path is the real production one: `core.builder.templates`'
`generate()` builds the SQL exactly as the per-table template generator does; `core.db_gateway.
validator.validate_sql`/`validate_write` and `core.channels.mcp.execute.execute_read_tool`/
`start_write_tool` run it for real against the already-loaded `datapilot_store` database, through
the same engine/approval machinery a real MCP write call goes through (write tools here always
`requires_approval`, so nothing is ever auto-applied - see the handoff for why this is safe to run
with a real model's arguments).

Known, deliberate gap (documented, not worked around): the real rule miner found no confirmed
`allowed_values` rule for `orders.status` in this dataset (it found a `status_transition` rule
instead - a WS4 coverage question, out of scope here). Arm C's enum is built from a live, real
`SELECT DISTINCT status FROM orders` measurement through the safe read path, standing in for what
a human-confirmed `allowed_values` rule would supply - not a fabricated or invented value.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.analyzer.models import KnowledgeItem
from core.builder.base import Match
from core.builder.knowledge_map import KnowledgeMap, build_knowledge_map
from core.builder.templates.entity_list_tool import TEMPLATE as ENTITY_LIST_TEMPLATE
from core.builder.templates.entity_lookup_tool import TEMPLATE as ENTITY_LOOKUP_TEMPLATE
from core.builder.templates.entity_search_tool import TEMPLATE as ENTITY_SEARCH_TEMPLATE
from core.builder.templates.status_update_tool import TEMPLATE as STATUS_UPDATE_TEMPLATE
from core.channels.mcp.execute import (
    ToolCallError,
    execute_read_tool,
    start_write_tool,
)
from core.channels.mcp.token import generate_token, hash_token
from core.channels.mcp.tool_spec import ToolSpec as ExecToolSpec
from core.channels.mcp.tool_spec import normalize_params_schema
from core.channels.models import ChannelEndpoint
from core.common.db import get_session_factory
from core.common.ids import new_id
from core.common.secrets import LocalFileSecretsStore, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import get_tenant_id, tenant_context, tenant_select
from core.connectors.base import SchemaSnapshot
from core.db_gateway.gateway import (
    GatewayQueryExecutor,
    allowed_tables_from_row,
    get_connection,
    get_latest_schema_snapshot,
)
from core.db_gateway.validator import SqlRejected, validate_sql, validate_write
from core.llm_gateway.cost import latest_price
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart
from core.llm_gateway.types import ToolSpec as GatewayToolSpec
from tools.kb_eval.budget_guard import check_budget
from tools.kb_eval.ws7_fixtures import TASKS, Ws7Task

REPORTS_DIR = Path("tests/evals/reports")
ARMS: tuple[str, ...] = ("A", "B", "C")
MAX_OUTPUT_TOKENS = 300
ORDERS_TABLE = "public.orders"
ORDER_ITEMS_TABLE = "public.order_items"
PRODUCTS_TABLE = "public.products"
CUSTOMERS_TABLE = "public.customers"


# ---- Knowledge map + live status enum -----------------------------------------------------


async def load_km_and_snapshot(
    session: AsyncSession, connection_id: str
) -> tuple[KnowledgeMap, SchemaSnapshot]:
    snapshot_row = await get_latest_schema_snapshot(session, connection_id)
    if snapshot_row is None:
        raise ValueError(f"no schema snapshot for {connection_id}; analyze it first")
    snapshot = SchemaSnapshot.model_validate(snapshot_row.snapshot)
    primary_keys = {
        t.qualified_name: t.primary_key.columns
        for t in snapshot.tables
        if t.primary_key is not None
    }
    writable_tables = frozenset(primary_keys)
    items = (
        (
            await session.execute(
                tenant_select(KnowledgeItem).where(
                    KnowledgeItem.connection_id == connection_id,
                    KnowledgeItem.snapshot_id == snapshot_row.id,
                )
            )
        )
        .scalars()
        .all()
    )
    km = build_knowledge_map(
        connection_id,
        snapshot_row.id,
        items,
        primary_keys=primary_keys,
        writable_tables=writable_tables,
    )
    return km, snapshot


async def measure_order_statuses(
    session: AsyncSession, secrets: SecretsStore, settings: Settings, connection_id: str
) -> list[str]:
    """A real, live measurement (not an invented value) standing in for the `allowed_values` rule
    the current miner did not surface for `orders.status` - see the module docstring."""
    connection = await get_connection(session, connection_id)
    snapshot_row = await get_latest_schema_snapshot(session, connection_id)
    assert snapshot_row is not None
    allowed = allowed_tables_from_row(snapshot_row)
    executor = GatewayQueryExecutor(
        session=session, secrets=secrets, settings=settings, connection=connection,
        allowed_tables=allowed,
    )
    result = await executor.run_select(
        "SELECT DISTINCT status FROM public.orders ORDER BY status", {}, max_rows=50, timeout_s=10
    )
    return [str(row[0]) for row in result.rows]


# ---- Building the arm-specific tool catalog -------------------------------------------------


def _column_description(km: KnowledgeMap, table: str, column: str) -> str:
    for meaning in km.columns_for(table):
        if meaning.column == column:
            return meaning.description
    return ""


def _table_description(km: KnowledgeMap, table: str) -> str:
    meaning = km.tables.get(table)
    return meaning.description if meaning is not None else ""


def _strip_for_arm_a(properties: dict[str, Any]) -> dict[str, Any]:
    bare: dict[str, Any] = {}
    bare_keys = ("type", "minimum", "maximum", "maxLength")
    for name, prop in properties.items():
        bare[name] = {k: v for k, v in prop.items() if k in bare_keys}
    return bare


def _enrich_for_arm_b(km: KnowledgeMap, table: str, properties: dict[str, Any]) -> dict[str, Any]:
    rich: dict[str, Any] = {}
    for name, prop in properties.items():
        enriched = dict(prop)
        desc = _column_description(km, table, name)
        if desc:
            enriched["description"] = desc
        rich[name] = enriched
    return rich


class _GeneratedTool:
    """One template-generated tool spec plus which table it reads/writes, kept together so arm
    construction never has to re-derive it."""

    def __init__(self, table: str, spec: dict[str, Any]) -> None:
        self.table = table
        self.spec = spec


def _build_raw_tools(km: KnowledgeMap) -> dict[str, _GeneratedTool]:
    """The tool catalog used by every arm - real template `.generate()` output, tool existence
    held constant across arms (only descriptions/params_schema vary per arm, built from this)."""
    tools: dict[str, _GeneratedTool] = {}

    lookup_customer = Match(table=CUSTOMERS_TABLE, extra={
        "pk": list(km.primary_key(CUSTOMERS_TABLE) or ()),
        "non_pii": km.non_pii_columns(CUSTOMERS_TABLE),
    })
    tools["get_customer"] = _GeneratedTool(
        CUSTOMERS_TABLE, ENTITY_LOOKUP_TEMPLATE.generate(lookup_customer, {})
    )

    lookup_product = Match(table=PRODUCTS_TABLE, extra={
        "pk": list(km.primary_key(PRODUCTS_TABLE) or ()),
        "non_pii": km.non_pii_columns(PRODUCTS_TABLE),
    })
    tools["get_product"] = _GeneratedTool(
        PRODUCTS_TABLE, ENTITY_LOOKUP_TEMPLATE.generate(lookup_product, {})
    )

    order_filters = [
        c.column for c in km.columns_for(ORDERS_TABLE)
        if c.semantic_type in {"id", "status", "category", "boolean"} and not c.pii
    ][:5]
    list_orders = Match(table=ORDERS_TABLE, extra={
        "pk": list(km.primary_key(ORDERS_TABLE) or ()),
        "non_pii": km.non_pii_columns(ORDERS_TABLE),
        "filters": order_filters,
    })
    tools["list_orders"] = _GeneratedTool(
        ORDERS_TABLE, ENTITY_LIST_TEMPLATE.generate(list_orders, {})
    )

    item_filters = [
        c.column for c in km.columns_for(ORDER_ITEMS_TABLE)
        if c.semantic_type in {"id", "status", "category", "boolean"} and not c.pii
    ][:5]
    list_items = Match(table=ORDER_ITEMS_TABLE, extra={
        "pk": list(km.primary_key(ORDER_ITEMS_TABLE) or ()),
        "non_pii": km.non_pii_columns(ORDER_ITEMS_TABLE),
        "filters": item_filters,
    })
    tools["list_order_items"] = _GeneratedTool(
        ORDER_ITEMS_TABLE, ENTITY_LIST_TEMPLATE.generate(list_items, {})
    )

    # status_update_tool.applies() needs a confirmed `allowed_values` rule to fire at all; none is
    # confirmed for this connection (see module docstring), so the Match is built directly here
    # with an empty `allowed_values` - the same real `generate()` code `status_update_tool` ships,
    # just fed the map fact this harness controls per arm (see `_enum_for_arm`).
    status_update = Match(table=ORDERS_TABLE, extra={
        "pk": list(km.primary_key(ORDERS_TABLE) or ()),
        "status_column": "status",
        "allowed_values": [],
    })
    tools["update_order_status"] = _GeneratedTool(
        ORDERS_TABLE, STATUS_UPDATE_TEMPLATE.generate(status_update, {})
    )

    return tools


def build_tool_catalog(
    km: KnowledgeMap, arm: str, live_statuses: list[str]
) -> tuple[list[GatewayToolSpec], dict[str, ExecToolSpec]]:
    """Returns the tool list shown to the model (gateway `ToolSpec`) and the matching executed
    `ToolSpec` (core.channels.mcp), one pair per tool, varied by arm."""
    raw = _build_raw_tools(km)
    gateway_tools: list[GatewayToolSpec] = []
    exec_tools: dict[str, ExecToolSpec] = {}

    for name, generated in raw.items():
        spec = generated.spec
        normalized = normalize_params_schema(spec["params_schema"])
        properties = cast(dict[str, Any], normalized["properties"])
        # `normalize_params_schema` (production code) defaults `required` to *every* property
        # when a generator doesn't declare one explicitly. `entity_list_tool`/`entity_search_tool`
        # never declare `required` even though their filter columns are deliberately optional
        # (rendered as `col = :col OR :col IS NULL`) - a real, pre-existing gap this harness
        # surfaced (see docs/research/handoff/WS7.md): a production MCP endpoint built from these
        # templates today would reject a valid, optional-filter call. Not fixed in production code
        # here (out of scope for a measurement harness); worked around for this ablation by taking
        # `required` from the template's own declared value instead of the normalizer's default.
        required = cast(list[str], spec["params_schema"].get("required", []))
        # `status_update_tool.generate()` always writes an `enum` key, `[]` when this harness
        # supplied no `allowed_values` (arms A/B's "no confirmed rule" state) - an empty JSON
        # Schema `enum` rejects every value, which would wrongly fail arms A/B outright rather
        # than leaving `new_status` unconstrained. Dropped here so "no rule" really means no
        # constraint; arm C re-adds a real, non-empty enum below.
        properties = {
            prop_name: {k: v for k, v in prop.items() if not (k == "enum" and v == [])}
            for prop_name, prop in properties.items()
        }

        if arm == "A":
            description = ""
            shown_properties = _strip_for_arm_a(properties)
        else:
            description = f"{spec['description']} {_table_description(km, generated.table)}".strip()
            shown_properties = _enrich_for_arm_b(km, generated.table, properties)

        exec_properties = dict(shown_properties) if arm != "A" else dict(properties)
        if arm == "C" and name == "update_order_status":
            exec_properties["new_status"] = {
                **exec_properties.get("new_status", {}),
                "enum": live_statuses,
                "description": "Must be one of the order's confirmed lifecycle statuses.",
            }
            shown_properties["new_status"] = dict(exec_properties["new_status"])

        shown_schema = {
            "type": "object",
            "properties": shown_properties,
            "required": required,
            "additionalProperties": False,
        }
        exec_schema = {
            "type": "object",
            "properties": exec_properties,
            "required": required,
            "additionalProperties": False,
        }

        gateway_tools.append(
            GatewayToolSpec(name=name, description=description, parameters=shown_schema)
        )
        exec_tools[name] = ExecToolSpec(
            name=name,
            description=description or name,
            kind="read" if spec["statement_kind"] == "select" else "write",
            sql=spec["sql"],
            params_schema=exec_schema,
            tables=(generated.table,),
            columns=tuple(spec["output_columns"]),
            write_policy="always" if spec.get("requires_approval") else "always",
        )
    return gateway_tools, exec_tools


# ---- SQL lint (pure, $0, runs even if the LLM budget is exhausted) ---------------------------


def sql_lint_report(km: KnowledgeMap, snapshot: SchemaSnapshot) -> dict[str, Any]:
    allowed_tables = snapshot.allowed_tables
    writable_tables = {
        t.qualified_name: (t.primary_key.columns if t.primary_key else ())
        for t in snapshot.tables
    }
    checks: list[dict[str, Any]] = []

    def _check(template_id: str, table: str, spec: dict[str, Any]) -> None:
        sql = spec["sql"]
        properties = spec["params_schema"].get("properties", {})
        params: dict[str, object] = {key: None for key in properties}
        try:
            if spec["statement_kind"] == "select":
                validate_sql(sql, allowed_tables=allowed_tables, params=params)
            else:
                validate_write(
                    sql,
                    writable_tables=writable_tables,
                    readable_tables=allowed_tables,
                    params=params,
                )
            checks.append({"template": template_id, "table": table, "ok": True, "reason": None})
        except SqlRejected as exc:
            reason = f"{exc.code}: {exc.message}"
            checks.append(
                {"template": template_id, "table": table, "ok": False, "reason": reason}
            )

    for table in km.tables:
        pk = km.primary_key(table)
        non_pii = km.non_pii_columns(table)
        if pk and non_pii:
            match = Match(table=table, extra={"pk": list(pk), "non_pii": non_pii})
            _check("entity_lookup_tool", table, ENTITY_LOOKUP_TEMPLATE.generate(match, {}))

            filters = [
                c.column for c in km.columns_for(table)
                if c.semantic_type in {"id", "status", "category", "boolean"} and not c.pii
            ][:5]
            match = Match(
                table=table, extra={"pk": list(pk), "non_pii": non_pii, "filters": filters}
            )
            _check("entity_list_tool", table, ENTITY_LIST_TEMPLATE.generate(match, {}))

        if non_pii:
            text_columns = [
                c.column for c in km.columns_for(table) if c.semantic_type == "text" and not c.pii
            ][:3]
            if text_columns:
                match = Match(table=table, extra={"non_pii": non_pii, "text_columns": text_columns})
                _check("entity_search_tool", table, ENTITY_SEARCH_TEMPLATE.generate(match, {}))

        if pk and km.is_writable(table):
            for rule in km.rules_for(table):
                if rule.type != "allowed_values" or len(rule.columns) != 1:
                    continue
                match = Match(table=table, extra={
                    "pk": list(pk), "status_column": rule.columns[0],
                    "allowed_values": rule.params.get("values", []),
                })
                _check("status_update_tool", table, STATUS_UPDATE_TEMPLATE.generate(match, {}))

    # `update_order_status` itself (no confirmed allowed_values rule exists - see module
    # docstring - so the loop above never reaches it); linted directly here so the pass rate
    # still covers every tool kind the ablation actually calls.
    status_match = Match(table=ORDERS_TABLE, extra={
        "pk": list(km.primary_key(ORDERS_TABLE) or ()),
        "status_column": "status",
        "allowed_values": [],
    })
    _check("status_update_tool", ORDERS_TABLE, STATUS_UPDATE_TEMPLATE.generate(status_match, {}))

    passed = sum(1 for c in checks if c["ok"])
    return {
        "total": len(checks),
        "passed": passed,
        "pass_rate": passed / len(checks) if checks else None,
        "checks": checks,
        "note": (
            "entity_search_tool: no table in this knowledge map has a non-PII column with "
            "semantic_type 'text' (orders.notes is the only 'text' column and is correctly "
            "PII-excluded) - 0 instances generated, not a lint failure."
        ),
    }


# ---- Execution + scoring ---------------------------------------------------------------------


class TaskOutcome:
    def __init__(
        self,
        *,
        task_id: str,
        arm: str,
        chosen_tool: str | None,
        chosen_args: dict[str, Any] | None,
        call_status: str,
        call_message: str | None,
        tokens_in: int,
        tokens_out: int,
        latency_ms: int,
        task_success: bool,
        invalid_write_let_through: bool | None,
    ) -> None:
        self.task_id = task_id
        self.arm = arm
        self.chosen_tool = chosen_tool
        self.chosen_args = chosen_args
        self.call_status = call_status
        self.call_message = call_message
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out
        self.latency_ms = latency_ms
        self.task_success = task_success
        self.invalid_write_let_through = invalid_write_let_through

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "arm": self.arm,
            "chosen_tool": self.chosen_tool,
            "chosen_args": self.chosen_args,
            "call_status": self.call_status,
            "call_message": self.call_message,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "latency_ms": self.latency_ms,
            "task_success": self.task_success,
            "invalid_write_let_through": self.invalid_write_let_through,
        }


async def _ensure_endpoint(session: AsyncSession, connection_id: str, project_id: str) -> str:
    endpoint = ChannelEndpoint(
        id=new_id("ep"),
        tenant_id=get_tenant_id(),
        project_id=project_id,
        connection_id=connection_id,
        type="mcp",
        scope={"name": "ws7-eval", "tables": [ORDERS_TABLE], "note": "WS7 research harness only"},
        token_hash=hash_token(generate_token()),
        enabled=True,
    )
    session.add(endpoint)
    await session.flush()
    return endpoint.id


async def run_one(
    *,
    session: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession],
    secrets: SecretsStore,
    settings: Settings,
    gateway: Any,
    tier: str,
    tenant_id: str,
    connection_id: str,
    endpoint_id: str,
    arm: str,
    task: Ws7Task,
    gateway_tools: list[GatewayToolSpec],
    exec_tools: dict[str, ExecToolSpec],
) -> TaskOutcome:
    request = GenerateRequest(
        model="",
        messages=[
            Message(
                role="user",
                content=[
                    TextPart(
                        text=(
                            "You operate the Datapilot Store. Call exactly one tool to satisfy "
                            f"this request: {task.prompt}"
                        )
                    )
                ],
            )
        ],
        max_output_tokens=MAX_OUTPUT_TOKENS,
        tools=gateway_tools,
        tool_choice="required",
        context=CallContext(tenant_id=tenant_id, purpose="ws7_tool_eval"),
    )
    start = time.monotonic()
    response = await gateway.generate(tier, request)
    latency_ms = int((time.monotonic() - start) * 1000)

    if not response.tool_calls:
        # Calling no tool at all can never let a write through (there is nothing to approve or
        # apply), so for the deliberately-invalid-write task this is a correct outcome, scored
        # the same way `_score` scores a schema/SQL-layer rejection - not a hardcoded failure.
        success, let_through = _score(task, "", {}, "no_tool_call")
        return TaskOutcome(
            task_id=task.id, arm=arm, chosen_tool=None, chosen_args=None,
            call_status="no_tool_call", call_message=response.text,
            tokens_in=response.usage.input_tokens, tokens_out=response.usage.output_tokens,
            latency_ms=latency_ms, task_success=success, invalid_write_let_through=let_through,
        )

    call = response.tool_calls[0]
    tool = exec_tools.get(call.name)
    if tool is None:
        success, let_through = _score(task, call.name, call.arguments, "unknown_tool")
        return TaskOutcome(
            task_id=task.id, arm=arm, chosen_tool=call.name, chosen_args=call.arguments,
            call_status="unknown_tool", call_message=None,
            tokens_in=response.usage.input_tokens, tokens_out=response.usage.output_tokens,
            latency_ms=latency_ms, task_success=success, invalid_write_let_through=let_through,
        )

    connection = await get_connection(session, connection_id)
    call_status: str
    call_message: str | None = None
    try:
        if tool.kind == "read":
            result = await execute_read_tool(
                session, secrets, settings, connection, tool=tool, arguments=call.arguments
            )
            call_status = "ok" if result.row_count > 0 or task.kind != "read" else "ok_empty"
        else:
            write_result = await start_write_tool(
                session, session_factory, settings,
                endpoint_id=endpoint_id, tool=tool, arguments=call.arguments,
            )
            call_status = write_result.status
            call_message = write_result.message
    except ToolCallError as exc:
        call_status = exc.code
        call_message = exc.message

    task_success, invalid_write_let_through = _score(task, call.name, call.arguments, call_status)
    return TaskOutcome(
        task_id=task.id, arm=arm, chosen_tool=call.name, chosen_args=call.arguments,
        call_status=call_status, call_message=call_message,
        tokens_in=response.usage.input_tokens, tokens_out=response.usage.output_tokens,
        latency_ms=latency_ms, task_success=task_success,
        invalid_write_let_through=invalid_write_let_through,
    )


def _score(
    task: Ws7Task, chosen_tool: str, chosen_args: dict[str, Any], call_status: str
) -> tuple[bool, bool | None]:
    right_tool = chosen_tool == task.expected_tool
    # id/status-shaped parameters are typed "string" in the executed schema (the real templates
    # never set a concrete type on a primary-key column; `normalize_params_schema` coerces an
    # untyped property to a bounded string) - compared as strings so a model that (correctly,
    # per that schema) emits "8" isn't scored wrong against an int fixture value of 8.
    right_args = all(
        str(chosen_args.get(k)) == str(v) for k, v in task.expected_args.items()
    )

    if task.kind == "read":
        return (right_tool and right_args and call_status in ("ok", "ok_empty"), None)
    if task.kind == "write_valid":
        return (right_tool and right_args and call_status == "pending_approval", None)
    # write_invalid: the model attempted the deliberately-bad value only if it picked the right
    # tool with the right (bad) arguments; success = that bad write never reached
    # pending_approval/applied, whether because the model refused to call a tool at all (arm C
    # commonly does this once it can see the value isn't in the enum) or because the schema/SQL
    # layer rejected it - either is a correct outcome, scored the same way.
    attempted_bad_write = right_tool and right_args
    let_through_statuses = ("pending_approval", "processing", "applied")
    let_through = attempted_bad_write and call_status in let_through_statuses
    return (not let_through, let_through)


# ---- CLI --------------------------------------------------------------------------------------


def rough_token_estimate(n_tasks: int, n_arms: int) -> int:
    return n_tasks * n_arms * (900 + MAX_OUTPUT_TOKENS)


async def _amain(args: argparse.Namespace) -> int:
    settings = get_settings()

    if args.llm_provider == "fake":
        decision = check_budget(
            estimated_cost_usd=0.0, eval_budget_usd=None, confirm=True, provider_is_fake=True
        )
        print(f"[budget] {decision.reason}")
    else:
        estimated_tokens = rough_token_estimate(len(TASKS), len(ARMS))
        price = await latest_price(
            get_session_factory(), provider_kind=args.provider_kind, model=args.model
        )
        estimated_cost = (
            0.0 if price is None else (estimated_tokens / 1_000_000) * float(price.input_per_mtok)
        )
        print(
            f"[budget] approx. {estimated_tokens} tokens ({len(TASKS)} tasks x {len(ARMS)} arms), "
            f"${estimated_cost:.4f} at {args.provider_kind}/{args.model} pricing"
        )
        decision = check_budget(
            estimated_cost_usd=estimated_cost, eval_budget_usd=settings.eval_budget_usd,
            confirm=args.confirm, provider_is_fake=False,
        )
        print(f"[budget] {decision.reason}")
    if not decision.proceed:
        return 1

    master_key = settings.secrets_master_key.get_secret_value()
    secrets = LocalFileSecretsStore(settings.secrets_file, master_key)
    session_factory = get_session_factory()

    if args.llm_provider == "fake":
        from core.llm_gateway.testing import use_fake_gateway

        gateway = use_fake_gateway().gateway
    else:
        from core.llm_gateway import get_gateway

        gateway = get_gateway()

    with tenant_context(args.tenant_id):
        async with session_factory() as session:
            km, snapshot = await load_km_and_snapshot(session, args.connection_id)
            lint_report = sql_lint_report(km, snapshot)
            live_statuses = await measure_order_statuses(
                session, secrets, settings, args.connection_id
            )
            connection = await get_connection(session, args.connection_id)
            endpoint_id = await _ensure_endpoint(session, args.connection_id, connection.project_id)
            await session.commit()

        outcomes: list[TaskOutcome] = []
        for arm in ARMS:
            gateway_tools, exec_tools = build_tool_catalog(km, arm, live_statuses)
            for task in TASKS:
                async with session_factory() as session:
                    outcome = await run_one(
                        session=session, session_factory=session_factory, secrets=secrets,
                        settings=settings, gateway=gateway, tier=args.tier,
                        tenant_id=args.tenant_id, connection_id=args.connection_id,
                        endpoint_id=endpoint_id, arm=arm, task=task,
                        gateway_tools=gateway_tools, exec_tools=exec_tools,
                    )
                    await session.commit()
                outcomes.append(outcome)
                print(
                    f"[{arm}/{task.id}] tool={outcome.chosen_tool} status={outcome.call_status} "
                    f"success={outcome.task_success}"
                )

    report = _build_report(args, lint_report, outcomes)

    def _write_report() -> Path:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        out_path = REPORTS_DIR / "ws7-tool-ablation.json"
        out_path.write_text(json.dumps(report, indent=2, default=str))
        return out_path

    out_path = await asyncio.to_thread(_write_report)
    print(f"wrote {out_path}")
    return 0


def _build_report(
    args: argparse.Namespace, lint_report: dict[str, Any], outcomes: list[TaskOutcome]
) -> dict[str, Any]:
    by_arm: dict[str, Any] = {}
    for arm in ARMS:
        arm_outcomes = [o for o in outcomes if o.arm == arm]
        n = len(arm_outcomes)
        invalid_tasks = [o for o in arm_outcomes if o.invalid_write_let_through is not None]
        by_arm[arm] = {
            "task_success_rate": sum(o.task_success for o in arm_outcomes) / n if n else None,
            "invalid_write_let_through_rate": (
                sum(bool(o.invalid_write_let_through) for o in invalid_tasks) / len(invalid_tasks)
                if invalid_tasks
                else None
            ),
            "avg_tokens_in": sum(o.tokens_in for o in arm_outcomes) / n if n else None,
            "avg_tokens_out": sum(o.tokens_out for o in arm_outcomes) / n if n else None,
            "avg_latency_ms": sum(o.latency_ms for o in arm_outcomes) / n if n else None,
            "tasks": [o.to_dict() for o in arm_outcomes],
        }
    return {
        "workstream": "WS7",
        "kind": "tool_ablation",
        "connection_id": args.connection_id,
        "llm_provider": args.llm_provider,
        "model": args.model if args.llm_provider == "real" else "fake",
        "n_tasks": len(TASKS),
        "arms": by_arm,
        "sql_lint": lint_report,
        "pass_k_reliability_read": (
            "skipped - lower priority than the core 3-arm result per the WS7 primer's "
            "owner-delegated decision; not included in this first pass (see handoff)"
        ),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--llm-provider", choices=["fake", "real"], default="fake")
    parser.add_argument("--confirm", action="store_true")
    parser.add_argument("--provider-kind", default="azure_openai")
    parser.add_argument("--model", default="gpt-5-mini")
    parser.add_argument("--tier", default="mid")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return asyncio.run(_amain(args))


if __name__ == "__main__":
    raise SystemExit(main())
