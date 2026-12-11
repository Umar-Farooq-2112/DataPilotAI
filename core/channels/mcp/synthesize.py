"""SPEC-017 R1/R2/R3: prompt-driven MCP tool drafting.

Mirrors `core/builder/nodes.py`'s `build_generate`/`build_validate` LLM-generate/validate/repair
pattern, with one difference: this runs from a plain FastAPI route
(`apps/api/routes/mcp_endpoints.py`), not an engine step, so it talks to an `LLMGateway` directly
(the same `GenerateRequest`/`CallContext` shape `apps/api/routes/llm.py`'s `/v1/llm/test` route
already uses) instead of through `ctx.llm`.

**No SQL this module produces ever bypasses the real guardrail.** Every candidate's SQL goes
through `core/db_gateway/validator.py`'s `validate_sql`/`validate_write` - the exact functions
`apps/api/routes/mcp_endpoints.py`'s hand-written-tool path already uses - before it becomes a
`ToolSpec`. The LLM's own claim about which tables a tool uses (`CandidateTool.tables`) is only
ever used to narrow which tables we *try* validating against; the tool's final `ToolSpec.tables`
is always the validator's own `referenced_tables` (what the SQL actually, provably touches), and
the set of tables validation is attempted against is the LLM's claim intersected with the
connection's real schema and the caller's own scope ceiling - never a bare trust of the LLM.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy.ext.asyncio import AsyncSession

from core.builder.knowledge_map import KnowledgeMap
from core.channels.mcp import generator
from core.channels.mcp.generator import GeneratedTool
from core.channels.mcp.knowledge import load_knowledge_map
from core.channels.mcp.tool_spec import ToolEffects, ToolSpec, WriteStep, normalize_params_schema
from core.channels.mcp.write_tool import validate_write_tool
from core.channels.models import ChannelEndpoint
from core.common.secrets import get_secrets_store
from core.common.settings import get_settings
from core.connectors.base import ForeignKeySnapshot, SchemaSnapshot, TableSnapshot
from core.connectors.models import Connection
from core.db_gateway import gateway as db_gateway
from core.db_gateway.validator import SqlRejected, validate_sql
from core.llm_gateway.gateway import LLMGateway
from core.llm_gateway.types import CallContext, GenerateRequest, Message, TextPart, Tier

PROMPTS_DIR = Path(__file__).parent / "prompts"

GENERATE_TIER: Tier = "top"


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


# ---- LLM request/response shapes ------------------------------------------------------------


class CandidateTool(BaseModel):
    """One LLM-drafted tool, before validation. `tables` is the LLM's own claim - advisory input
    used only to pick which tables to try validating against, never trusted as authorization.
    `action` says what this candidate does to the endpoint's tool set: `"add"` a new tool,
    `"update"` an existing one (by `name`), or `"delete"` one (by `name` alone - every other field
    is irrelevant and the model is told to leave them blank)."""

    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    kind: Literal["read", "write"] = "read"
    sql: str = ""
    tables: list[str] = Field(default_factory=list)
    params_schema: dict[str, Any] = Field(default_factory=dict)
    write_policy: str = "always"
    action: Literal["add", "update", "delete"] = "add"
    #: SPEC-022 R10: a multi-statement write tool's chained statements (JSON-encoded string on the
    #: wire). The model never sets effects; `validate_write_tool` computes them.
    steps: list[WriteStep] = Field(default_factory=list)

    #: Set when `steps` was valid JSON but a step was malformed; `_validate_candidate` rejects the
    #: candidate with it so only this candidate fails (and gets repaired), not the whole draft.
    steps_error: str | None = Field(default=None, exclude=True)

    @model_validator(mode="before")
    @classmethod
    def _parse_steps(cls, data: object) -> object:
        # Same wire convention as `params_schema`; a non-JSON string degrades to no steps.
        if not isinstance(data, dict) or "steps" not in data:
            return data
        raw = data["steps"]
        if isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw else []
            except ValueError:
                raw = []
        if not isinstance(raw, list):
            raw = []
        try:
            steps = [WriteStep.model_validate(item) for item in raw]
        except ValidationError as exc:
            first = exc.errors()[0]
            where = ".".join(str(x) for x in first["loc"])
            return {**data, "steps": [], "steps_error": f"{where}: {first['msg']}"}
        return {**data, "steps": steps}

    @field_validator("write_policy", mode="after")
    @classmethod
    def _coerce_write_policy(cls, value: str) -> str:
        """The model sometimes puts free text ("read_only", a sentence) here; `ToolSpec` rejects it
        with a pydantic error that surfaced as a 500 for the whole draft (found live: 8 of 78).
        Anything that is not a valid policy becomes the safe default."""
        valid = re.fullmatch(r"auto|always|auto_if_rows_under:\d+", value)
        return value if valid else "always"

    @field_validator("params_schema", mode="before")
    @classmethod
    def _parse_params_schema(cls, value: object) -> object:
        # The model returns this as a JSON-encoded string, not a nested object (see
        # `RESPONSE_SCHEMA` below): OpenAI/Azure's strict structured-output mode requires every
        # object in the schema to declare a fixed, closed set of properties, which a per-tool,
        # genuinely-arbitrary JSON Schema can't do. An empty or unparsable string degrades to "no
        # parameters" rather than failing the whole draft.
        if isinstance(value, str):
            try:
                loaded = json.loads(value) if value else {}
            except ValueError:
                return {}
            return loaded if isinstance(loaded, dict) else {}
        return value


class _DraftResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tools: list[CandidateTool] = Field(default_factory=list)
    #: The model's own explanation, always read (never just discarded) when `tools` ends up empty
    #: or a candidate can't be applied - e.g. "renaming a connection isn't a tool, use the
    #: Connections page instead" or "there's no tool named 'list_categories' on this endpoint to
    #: delete" - so the caller gets that instead of a generic "nothing usable" message.
    message: str = ""


#: Strict-mode compliant for OpenAI/Azure's native structured output (R2): every object declares
#: `additionalProperties: false` and lists every one of its own properties in `required` -- both
#: are hard requirements of "strict": true (see `core/llm_gateway/providers/_openai_shared.py`'s
#: `build_response_format`), and omitting either makes Azure/OpenAI reject the whole request with
#: a 400 *before* the model ever runs, which `synthesize.py`'s `_call_llm` then swallows into a
#: generic "the model did not return any candidate tools" -- reproduced directly against a real
#: Azure deployment (gpt-5-mini): "Invalid schema for response_format 'response': In context=(),
#: 'additionalProperties' is required to be supplied and to be false." `params_schema` is a JSON
#: Schema for the tool's own parameters, which is itself genuinely arbitrary/open -- strict mode
#: can't represent that, so it travels as a JSON-encoded string instead (see
#: `CandidateTool._parse_params_schema` above) rather than a nested `"type": "object"`.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "tools": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "kind": {"type": "string", "enum": ["read", "write"]},
                    "sql": {"type": "string"},
                    "tables": {"type": "array", "items": {"type": "string"}},
                    "params_schema": {"type": "string"},
                    "write_policy": {"type": "string"},
                    "action": {"type": "string", "enum": ["add", "update", "delete"]},
                    "steps": {"type": "string"},
                },
                "required": [
                    "name",
                    "description",
                    "kind",
                    "sql",
                    "tables",
                    "params_schema",
                    "write_policy",
                    "action",
                    "steps",
                ],
                "additionalProperties": False,
            },
        },
        "message": {"type": "string"},
    },
    "required": ["tools", "message"],
    "additionalProperties": False,
}


# ---- Result shape ----------------------------------------------------------------------------


@dataclass(frozen=True)
class FailedDraft:
    intent: str
    error: str


@dataclass
class SynthesizeResult:
    tools: list[GeneratedTool] = field(default_factory=list)
    tables_used: list[str] = field(default_factory=list)
    failed: list[FailedDraft] = field(default_factory=list)
    #: Names of existing tools the model proposed removing (`action: "delete"`), validated to
    #: actually exist on `existing_endpoint` - applied via `PATCH .../{id}`'s `remove_tools`.
    deletions: list[str] = field(default_factory=list)
    #: The model's own free-text note, if any - surfaced alongside `tools`/`failed` even on a
    #: partial success, not just when everything failed.
    message: str = ""


# ---- Prompt building --------------------------------------------------------------------------


MAX_COLUMNS_PER_TABLE = 40


def _fk_target(fk: ForeignKeySnapshot) -> str:
    return f"{fk.referenced_schema}.{fk.referenced_table}({', '.join(fk.referenced_columns)})"


def _table_summary(tables: list[TableSnapshot], *, knowledge_map: KnowledgeMap | None) -> str:
    """Every column (types, nullability, keys) and every foreign key: the drafter must see PII-ish
    columns and the join graph. `knowledge_map` is unused here, kept for call-site stability."""
    del knowledge_map
    if not tables:
        return "(no tables available)"
    lines: list[str] = []
    relationships: list[str] = []
    for table in tables:
        pk = set(table.primary_key.columns) if table.primary_key else set()
        cols = [
            f"{c.name} {c.data_type}{' PK' if c.name in pk else ''}"
            f"{'' if c.nullable else ' NOT NULL'}"
            for c in table.columns
        ]
        extra = len(cols) - MAX_COLUMNS_PER_TABLE
        if extra > 0:
            # Key columns stay visible even when the list is truncated.
            keep = {n for fk in table.foreign_keys for n in fk.columns} | pk
            shown = cols[:MAX_COLUMNS_PER_TABLE] + [
                c for c in cols[MAX_COLUMNS_PER_TABLE:] if c.split(" ")[0] in keep
            ]
            cols = shown + [f"... ({len(cols) - len(shown)} more columns not shown)"]
        head = f"- {table.qualified_name} [{table.kind}]"
        if table.comment:
            head += f" -- {' '.join(table.comment.split())[:200]}"
        lines.append(head)
        lines.append(f"    columns: {', '.join(cols)}")
        for fk in table.foreign_keys:
            on_delete = f" [on delete {fk.on_delete.replace('_', ' ')}]" if fk.on_delete else ""
            lines.append(f"    FK: {', '.join(fk.columns)} -> {_fk_target(fk)}{on_delete}")
            for child_col, parent_col in zip(fk.columns, fk.referenced_columns, strict=False):
                relationships.append(
                    f"{table.qualified_name}.{child_col} -> "
                    f"{fk.referenced_schema}.{fk.referenced_table}.{parent_col}"
                )
        for uc in table.unique_constraints:
            lines.append(f"    UNIQUE: {', '.join(uc.columns)}")
    if relationships:
        lines.append("relationships (child.col -> parent.col):")
        lines.extend(f"- {r}" for r in relationships)
    return "\n".join(lines)


def _knowledge_map_summary(knowledge_map: KnowledgeMap | None) -> str:
    if knowledge_map is None:
        return "(this connection has not been analyzed yet; no knowledge map is available)"
    lines = [
        f"- {meaning.table}: {meaning.description}" for meaning in knowledge_map.tables.values()
    ]
    return "\n".join(lines) if lines else "(empty)"


def _existing_tools_summary(endpoint: ChannelEndpoint | None) -> str:
    if endpoint is None:
        return "(none - this is a new endpoint)"
    tools = endpoint.scope.get("tools", [])
    if not tools:
        return "(none yet)"
    return "\n".join(f"- {t.get('name')} ({t.get('kind')}): {t.get('description')}" for t in tools)


def _build_prompt(
    *,
    request: str,
    tables: list[TableSnapshot],
    knowledge_map: KnowledgeMap | None,
    existing_endpoint: ChannelEndpoint | None,
) -> str:
    return (
        _prompt("synthesize_tools.v3.md")
        .replace("{request}", request)
        .replace("{tables}", _table_summary(tables, knowledge_map=knowledge_map))
        .replace("{knowledge_map}", _knowledge_map_summary(knowledge_map))
        .replace("{existing_tools}", _existing_tools_summary(existing_endpoint))
    )


def _build_repair_prompt(
    *, request: str, tables: list[TableSnapshot], errors: dict[str, tuple[str, str]]
) -> str:
    errors_text = "\n".join(
        f"- {name}: [{code}] {message}" for name, (code, message) in errors.items()
    )
    return (
        _prompt("synthesize_tools_repair.v3.md")
        .replace("{request}", request)
        .replace("{tables}", _table_summary(tables, knowledge_map=None))
        .replace("{errors}", errors_text or json.dumps({}))
    )


async def _call_llm(
    llm_gateway: LLMGateway, *, tenant_id: str, prompt: str, purpose: str
) -> _DraftResponse | None:
    """Best-effort structured call (mirrors `core/builder/nodes.py`'s `_llm_json`): returns `None`
    on any failure rather than raising, so the caller can report "the model gave nothing usable"
    as a failed draft instead of a 500."""
    request = GenerateRequest(
        model="",
        messages=[Message(role="user", content=[TextPart(text=prompt)])],
        max_output_tokens=16_000,
        response_schema=RESPONSE_SCHEMA,
        context=CallContext(tenant_id=tenant_id, purpose=purpose),
    )
    try:
        response = await llm_gateway.generate(GENERATE_TIER, request)
    except Exception:  # noqa: BLE001 - any gateway/provider error degrades to "nothing usable"
        return None
    if response.parsed is None:
        return None
    try:
        return _DraftResponse.model_validate(response.parsed)
    except Exception:  # noqa: BLE001 - malformed structured output degrades the same way
        return None


# ---- Validation (the one path every candidate's SQL must pass) --------------------------------


def _validate_candidate(
    candidate: CandidateTool,
    *,
    tables_by_name: dict[str, TableSnapshot],
    schema_tables: frozenset[str],
    scope_ceiling: frozenset[str] | None,
    knowledge_map: KnowledgeMap | None,
    connection_writable: bool,
) -> GeneratedTool:
    """Validates one candidate's SQL through the real `validate_sql`/`validate_write` and returns
    a `GeneratedTool` (spec + any PII/no-knowledge-map warnings), or raises `SqlRejected`. The
    tables the candidate is validated against are the LLM's own claim intersected with the
    connection's real schema and any scope ceiling (a user-given `tables` list, or an existing
    endpoint's own declared `tables`) - never the LLM's claim alone."""
    if candidate.steps_error and candidate.kind == "write" and candidate.action != "delete":
        raise SqlRejected("forbidden_statement", f"steps: {candidate.steps_error}")
    claimed = frozenset(candidate.tables)
    allowed = claimed & schema_tables
    if scope_ceiling is not None:
        allowed = allowed & scope_ceiling
    params: dict[str, object] = {k: None for k in candidate.params_schema.get("properties", {})}
    effects: ToolEffects | None = None

    if candidate.kind == "write" and not connection_writable:
        raise SqlRejected("no_write_login", "this connection has no write login configured")

    if candidate.kind == "read":
        validated = validate_sql(candidate.sql, allowed_tables=allowed, params=params)
        referenced = validated.referenced_tables
    else:
        writable_tables = {
            t.qualified_name: (t.primary_key.columns if t.primary_key else ())
            for t in tables_by_name.values()
            if t.qualified_name in allowed
        }
        validated_write = validate_write_tool(
            sql=candidate.sql,
            steps=candidate.steps,
            params_schema=normalize_params_schema(candidate.params_schema),
            writable_tables=writable_tables,
            readable_tables=allowed,
            tables_by_name=tables_by_name,
            max_steps=get_settings().mcp_max_write_steps,
        )
        referenced = frozenset(validated_write.tables)
        effects = validated_write.effects

    columns: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    if candidate.kind == "read":
        seen: list[str] = []
        all_warnings: list[str] = []
        for table_name in sorted(referenced):
            table = tables_by_name.get(table_name)
            if table is None:
                continue
            cols, table_warnings = generator.output_columns_for(table, knowledge_map=knowledge_map)
            all_warnings.extend(table_warnings)
            for c in cols:
                if c not in seen:
                    seen.append(c)
        columns = tuple(seen)
        warnings = tuple(dict.fromkeys(all_warnings))

    spec = ToolSpec(
        name=candidate.name,
        description=candidate.description,
        kind=candidate.kind,
        sql=candidate.sql,
        steps=tuple(candidate.steps),
        effects=effects,
        params_schema=normalize_params_schema(candidate.params_schema),
        tables=tuple(sorted(referenced)),
        columns=columns,
        write_policy=candidate.write_policy,
    )
    return GeneratedTool(spec=spec, warnings=warnings)


# ---- Entry point -------------------------------------------------------------------------------


async def synthesize_tools(
    session: AsyncSession,
    llm_gateway: LLMGateway,
    *,
    connection: Connection,
    prompt: str,
    tenant_id: str,
    tables: list[str] | None,
    existing_endpoint: ChannelEndpoint | None,
) -> SynthesizeResult:
    settings = get_settings()
    secrets = get_secrets_store()

    snapshot_row = await db_gateway.get_latest_schema_snapshot(session, connection.id)
    if snapshot_row is None:
        snapshot_row = await db_gateway.create_schema_snapshot(session, secrets, connection)
    snapshot = SchemaSnapshot.model_validate(snapshot_row.snapshot)
    tables_by_name = {t.qualified_name: t for t in snapshot.tables}
    schema_tables = snapshot.allowed_tables

    scope_ceiling: frozenset[str] | None = None
    if existing_endpoint is not None:
        scope_ceiling = frozenset(existing_endpoint.scope.get("tables", []))
    elif tables:
        scope_ceiling = frozenset(tables)

    if scope_ceiling is not None:
        pickable_tables = [
            tables_by_name[name] for name in sorted(scope_ceiling) if name in tables_by_name
        ]
    else:
        pickable_tables = list(snapshot.tables)

    knowledge_map = await load_knowledge_map(session, connection.id, snapshot_row.id)
    connection_writable = connection.write_secret_ref is not None

    initial_prompt = _build_prompt(
        request=prompt,
        tables=pickable_tables,
        knowledge_map=knowledge_map,
        existing_endpoint=existing_endpoint,
    )
    response = await _call_llm(
        llm_gateway, tenant_id=tenant_id, prompt=initial_prompt, purpose="mcp.synthesize_tools"
    )
    if response is None:
        return SynthesizeResult(
            failed=[
                FailedDraft(intent=prompt, error="the model did not return any candidate tools")
            ]
        )
    candidates = response.tools
    if not candidates:
        # The model's own explanation (e.g. "that's not a tool I can add/edit/remove here", or a
        # plain answer to a question) beats the generic fallback whenever it gave one. It is
        # surfaced only as `message`, not also duplicated into `failed` - nothing was actually
        # attempted and failed here, so a "Could not be drafted" card repeating it back would be
        # misleading. `failed` only gets the generic fallback when the model gave no message at
        # all, so a caller that only reads `failed` never sees silence.
        message = response.message.strip()
        return SynthesizeResult(
            failed=(
                []
                if message
                else [
                    FailedDraft(intent=prompt, error="the model did not return any candidate tools")
                ]
            ),
            message=message,
        )

    existing_tool_names = (
        {t.get("name") for t in existing_endpoint.scope.get("tools", [])}
        if existing_endpoint is not None
        else set()
    )
    delete_candidates = [c for c in candidates if c.action == "delete"]
    build_candidates = [c for c in candidates if c.action != "delete"]

    deletions: list[str] = []
    delete_failures: list[FailedDraft] = []
    for candidate in delete_candidates:
        if candidate.name not in existing_tool_names:
            delete_failures.append(
                FailedDraft(
                    intent=f"delete {candidate.name!r}",
                    error=f"there is no tool named {candidate.name!r} on this endpoint to delete",
                )
            )
        else:
            deletions.append(candidate.name)

    successes: dict[str, GeneratedTool] = {}
    errors: dict[str, tuple[str, str]] = {}
    pending: dict[str, CandidateTool] = {c.name: c for c in build_candidates}

    repairs = 0
    while pending:
        next_errors: dict[str, tuple[str, str]] = {}
        for name, candidate in pending.items():
            try:
                generated = _validate_candidate(
                    candidate,
                    tables_by_name=tables_by_name,
                    schema_tables=schema_tables,
                    scope_ceiling=scope_ceiling,
                    knowledge_map=knowledge_map,
                    connection_writable=connection_writable,
                )
            except SqlRejected as exc:
                next_errors[name] = (exc.code, exc.message)
                continue
            successes[name] = generated
            errors.pop(name, None)

        errors.update(next_errors)
        if not next_errors:
            break
        if repairs >= settings.builder_max_repairs:
            break

        repair_prompt = _build_repair_prompt(
            request=prompt, tables=pickable_tables, errors=next_errors
        )
        repair_response = await _call_llm(
            llm_gateway,
            tenant_id=tenant_id,
            prompt=repair_prompt,
            purpose="mcp.synthesize_tools_repair",
        )
        repairs += 1
        if not repair_response or not repair_response.tools:
            break
        repaired_by_name = {c.name: c for c in repair_response.tools}
        pending = {name: repaired_by_name[name] for name in next_errors if name in repaired_by_name}

    failed = delete_failures + [
        FailedDraft(intent=f"tool {name!r}", error=f"[{code}] {message}")
        for name, (code, message) in errors.items()
        if name not in successes
    ]

    tools = [successes[name] for name in successes]
    tables_used = sorted({t for generated in tools for t in generated.spec.tables})
    return SynthesizeResult(
        tools=tools,
        tables_used=tables_used,
        failed=failed,
        deletions=deletions,
        message=response.message,
    )


__all__ = [
    "CandidateTool",
    "FailedDraft",
    "SynthesizeResult",
    "synthesize_tools",
]
