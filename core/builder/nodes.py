"""The `suggest_*`/`build_*` internal nodes (SPEC-011 R2/R7).

**Deviation from the spec's literal module list** (flagged here and in the spec's "Implemented"
section): the spec lists `core/blocks/builder_nodes (internal)`, mirroring `core/blocks/*.py`'s
ordinary node modules. These nodes are defined in `core/builder/nodes.py` instead, exactly
mirroring the `core/analyzer/nodes.py` precedent (SPEC-008's `kb_*` internal nodes): both modules
register nodes from outside `core/blocks` because they need a capability `core/blocks`/
`core/workflows`/`core/triggers` are deliberately forbidden from reaching (the import-linter
contract "workflow schema/nodes never talk to a database or a model directly", SPEC-006 AC16) - a
*real*, table-scoped SQL check (`core/builder/sql_check.py`, pure parsing, no I/O) and
`core.workflows.validate.validate()` itself. Every node here still only ever touches the customer
database through `ctx.db` and a model through `ctx.llm`, exactly as the hard rule in `CLAUDE.md`
requires; only the platform's own tables (`suggestions`, `agents`, `workflows`) are read/written
directly, through `core.common.db.session_scope()` inside `ctx.side_effect`, the same pattern
`core/analyzer/nodes.py`'s `kb_persist` already uses for its own platform-table writes.
"""

from __future__ import annotations

import builtins
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete as sa_delete

from core.analyzer.models import KnowledgeItem
from core.blocks.base import Block, NodeSpec, StepContext, StepResult
from core.blocks.registry import list_nodes, register_node
from core.builder.base import Match, Template
from core.builder.knowledge_map import KnowledgeMap, build_knowledge_map
from core.builder.models import Suggestion
from core.builder.spec_helpers import sql_validation_workflow
from core.builder.sql_check import SnapshotSqlChecker
from core.builder.templates import TEMPLATES
from core.common.db import session_scope
from core.common.ids import new_id
from core.common.settings import get_settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.connectors.models import Connection
from core.engine.errors import NonRetryableError
from core.workflows.lint import LintIssue, lint_workflow
from core.workflows.models import Agent, Workflow

# `core.workflows.validate` is imported lazily, inside each function that needs it, never at
# module scope: `core.workflows.validate` itself imports `core.blocks.registry` (for the node
# catalog), and `core.blocks.registry` imports this module (`core.builder.nodes`) to register
# these nodes - a genuine import cycle that only resolves once both modules have finished
# executing their top level, i.e. after `import` time, not during it.

PROMPTS_DIR = Path(__file__).parent / "prompts"


def _prompt(name: str) -> str:
    return (PROMPTS_DIR / name).read_text(encoding="utf-8")


async def _llm_json(
    ctx: StepContext,
    *,
    tier: str,
    prompt: str,
    schema: dict[str, Any],
    max_output_tokens: int,
    purpose: str,
) -> dict[str, Any] | None:
    """Best-effort structured call: returns `None` (never raises) on any LLM failure, so callers
    can fall back to deterministic behavior (R5)."""
    try:
        result = await ctx.llm.generate(
            tier,
            prompt=prompt,
            response_schema=schema,
            max_output_tokens=max_output_tokens,
            purpose=purpose,
        )
    except Exception:  # noqa: BLE001 - any gateway/provider error falls back deterministically
        return None
    output = result.get("output")
    return output if isinstance(output, dict) else None


async def _load_knowledge_map(ctx: StepContext, connection_id: str) -> KnowledgeMap:
    snapshot_id, _hash, snapshot = await ctx.db.get_schema_snapshot()
    primary_keys = {
        t.qualified_name: t.primary_key.columns
        for t in snapshot.tables
        if t.primary_key is not None
    }
    # shortcut: whether a table is writable really depends on the write login's own grants, which
    # schema introspection (the read login) cannot see; any table with a primary key is treated as
    # a writable candidate, and the real write path (SPEC-009) still blocks it if that guess is
    # wrong. See `docs/knowledge-map/suggestions.md`.
    writable_tables = frozenset(primary_keys)

    async with session_scope() as session:
        items = (
            (
                await session.execute(
                    tenant_select(KnowledgeItem).where(
                        KnowledgeItem.connection_id == connection_id,
                        KnowledgeItem.snapshot_id == snapshot_id,
                        KnowledgeItem.kind.in_(
                            ("table_meaning", "column_meaning", "relationship", "rule", "trend")
                        ),
                    )
                )
            )
            .scalars()
            .all()
        )
    return build_knowledge_map(
        connection_id,
        snapshot_id,
        items,
        primary_keys=primary_keys,
        writable_tables=writable_tables,
    )


def _knowledge_item_ids(km: KnowledgeMap, match: Match) -> list[str]:
    ids: list[str] = []
    table_meaning = km.tables.get(match.table)
    if table_meaning is not None and table_meaning.item_id:
        ids.append(table_meaning.item_id)
    rule = match.extra.get("rule")
    rule_item_id = getattr(rule, "item_id", "") if rule is not None else ""
    if rule_item_id:
        ids.append(rule_item_id)
    return ids


async def _validate_spec(
    template: Template, spec: dict[str, Any], checker: SnapshotSqlChecker
) -> bool:
    from core.workflows.validate import validate

    if template.kind == "mcp_tool":
        wrapped = sql_validation_workflow(
            spec["sql"], {}, statement_kind=spec["statement_kind"]
        )
        report = await validate(wrapped, sql_checker=checker)
    else:
        report = await validate(spec, sql_checker=checker)
    return report.valid


def _deterministic_rewrite(title: str, description: str, rationale: str) -> dict[str, str]:
    return {"title": title, "description": description, "rationale": rationale}


# ---- suggest_generate -------------------------------------------------------------------------


class SuggestGenerateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SuggestGenerateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[dict[str, Any]]


NODE_SPEC_SUGGEST_GENERATE = register_node(
    NodeSpec(
        type="suggest_generate",
        kind="block",
        version=1,
        category="ai",
        display_name="Suggestions: generate",
        description="Runs every applicable template, scores and rewrites each suggestion (R2-R5).",
        side_effects="calls_model",
        config_model=SuggestGenerateConfig,
        output_model=SuggestGenerateOutput,
        example={},
        internal=True,
    )
)


class SuggestGenerateBlock:
    type = "suggest_generate"
    version = 1
    config_schema: builtins.type[BaseModel] = SuggestGenerateConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        connection_id = ctx.run.trigger_payload["connection_id"]
        settings = get_settings()
        km = await _load_knowledge_map(ctx, connection_id)
        _snapshot_id, _hash, snapshot = await ctx.db.get_schema_snapshot()
        checker = SnapshotSqlChecker(snapshot)

        candidates: list[dict[str, Any]] = []
        for template in TEMPLATES:
            for match in template.applies(km):
                try:
                    evidence = await template.evidence(match, ctx.db)
                except Exception:  # noqa: BLE001 - one bad match never fails the whole run
                    continue
                spec = template.generate(match, evidence)
                if not await _validate_spec(template, spec, checker):
                    continue
                score = template.score(match, evidence, km)
                title, description, rationale = await self._title_description_rationale(
                    ctx, template, match, evidence, score.total
                )
                candidates.append(
                    {
                        "kind": template.kind,
                        "template_id": template.id,
                        "title": title,
                        "description": description,
                        "rationale": rationale,
                        "score": score.total,
                        "evidence": {
                            **evidence,
                            "impact": score.impact,
                            "confidence": score.confidence,
                            "feasibility": score.feasibility,
                        },
                        "spec": spec,
                        "generated_by": "template",
                        "knowledge_item_ids": _knowledge_item_ids(km, match),
                    }
                )

        if settings.suggest_llm_extras:
            candidates.extend(await self._llm_extras(ctx, km))

        candidates.sort(key=lambda c: c["score"], reverse=True)
        return StepResult(output=SuggestGenerateOutput(candidates=candidates).model_dump())

    async def _title_description_rationale(
        self,
        ctx: StepContext,
        template: Template,
        match: Match,
        evidence: dict[str, Any],
        score: float,
    ) -> tuple[str, str, str]:
        entity = match.table.rpartition(".")[2]
        fallback_title = f"{template.id.replace('_', ' ').title()}: {entity}"
        fallback_description = f"Evidence: {json.dumps(evidence, default=str)}"
        fallback_rationale = f"Scored {score:.2f} from evidence on {match.table}."
        prompt = _prompt("suggestion_rewrite.v1.md").replace(
            "{evidence}",
            json.dumps(
                {"template": template.id, "table": match.table, "evidence": evidence},
                default=str,
            ),
        )
        schema = {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "description": {"type": "string"},
                "rationale": {"type": "string"},
            },
            "required": ["title", "description", "rationale"],
        }
        output = await _llm_json(
            ctx, tier="small", prompt=prompt, schema=schema, max_output_tokens=300,
            purpose="builder.suggest_rewrite",
        )
        if output is None:
            return fallback_title, fallback_description, fallback_rationale
        return (
            str(output.get("title") or fallback_title),
            str(output.get("description") or fallback_description),
            str(output.get("rationale") or fallback_rationale),
        )

    async def _llm_extras(self, ctx: StepContext, km: KnowledgeMap) -> list[dict[str, Any]]:
        schema_summary = {
            "tables": [
                {"table": t.table, "description": t.description, "role": t.role}
                for t in km.tables.values()
            ],
            "confirmed_rules": [
                {"table": r.table, "type": r.type, "columns": r.columns}
                for rules in km.rules.values()
                for r in rules
            ],
        }
        prompt = _prompt("suggestion_extra.v1.md").replace(
            "{schema}", json.dumps(schema_summary, default=str)
        )
        schema = {
            "type": "object",
            "properties": {
                "ideas": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string"},
                            "description": {"type": "string"},
                            "rationale": {"type": "string"},
                            "request": {"type": "string"},
                        },
                        "required": ["title", "description", "rationale", "request"],
                    },
                }
            },
            "required": ["ideas"],
        }
        output = await _llm_json(
            ctx, tier="mid", prompt=prompt, schema=schema, max_output_tokens=800,
            purpose="builder.suggest_extras",
        )
        if output is None:
            return []
        out: list[dict[str, Any]] = []
        for idea in (output.get("ideas") or [])[:3]:
            out.append(
                {
                    "kind": "workflow",
                    "template_id": None,
                    "title": str(idea.get("title", "")),
                    "description": str(idea.get("description", "")),
                    "rationale": str(idea.get("rationale", "")),
                    "score": 0.3,
                    "evidence": {"request": str(idea.get("request", ""))},
                    "spec": None,
                    "generated_by": "llm",
                    "knowledge_item_ids": [],
                }
            )
        return out


_suggest_generate_block: Block = SuggestGenerateBlock()


# ---- suggest_persist ----------------------------------------------------------------------


class SuggestPersistConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SuggestPersistOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    new_count: int


NODE_SPEC_SUGGEST_PERSIST = register_node(
    NodeSpec(
        type="suggest_persist",
        kind="block",
        version=1,
        category="data",
        display_name="Suggestions: persist",
        description="Replaces this connection's `new` suggestions; keeps `built`/`dismissed` (R2).",
        side_effects="writes_database",
        config_model=SuggestPersistConfig,
        output_model=SuggestPersistOutput,
        example={},
        internal=True,
    )
)


class SuggestPersistBlock:
    type = "suggest_persist"
    version = 1
    config_schema: builtins.type[BaseModel] = SuggestPersistConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        connection_id = ctx.run.trigger_payload["connection_id"]
        candidates = inputs.get("suggest_generate", {}).get("candidates", [])

        async def _write() -> int:
            async with session_scope() as session:
                tenant_id = get_tenant_id()
                await session.execute(
                    sa_delete(Suggestion).where(
                        Suggestion.tenant_id == tenant_id,
                        Suggestion.connection_id == connection_id,
                        Suggestion.status == "new",
                    )
                )
                for candidate in candidates:
                    session.add(
                        Suggestion(
                            id=new_id("sug"),
                            tenant_id=tenant_id,
                            connection_id=connection_id,
                            kind=candidate["kind"],
                            title=candidate["title"],
                            description=candidate["description"],
                            rationale=candidate["rationale"],
                            knowledge_item_ids=candidate["knowledge_item_ids"],
                            status="new",
                            template_id=candidate["template_id"],
                            score=candidate["score"],
                            evidence=candidate["evidence"],
                            spec=candidate["spec"],
                            generated_by=candidate["generated_by"],
                        )
                    )
                await session.commit()
                return len(candidates)

        new_count = await ctx.side_effect("suggest_persist", ctx.run.run_id, _write)
        return StepResult(output=SuggestPersistOutput(new_count=new_count).model_dump())


_suggest_persist_block: Block = SuggestPersistBlock()


# ---- build_context ------------------------------------------------------------------------


class BuildContextConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildContextOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tables: list[str]
    schema_context: dict[str, Any]


NODE_SPEC_BUILD_CONTEXT = register_node(
    NodeSpec(
        type="build_context",
        kind="block",
        version=1,
        category="ai",
        display_name="Builder: pick context",
        description="Picks up to BUILDER_MAX_TABLES relevant tables for the request (R7.1).",
        side_effects="calls_model",
        config_model=BuildContextConfig,
        output_model=BuildContextOutput,
        example={},
        internal=True,
    )
)


def _schema_context(km: KnowledgeMap, tables: list[str]) -> dict[str, Any]:
    context: dict[str, Any] = {}
    for table in tables:
        meaning = km.tables.get(table)
        context[table] = {
            "description": meaning.description if meaning is not None else "",
            "role": meaning.role if meaning is not None else "other",
            "columns": [
                {
                    "name": c.column,
                    "description": c.description,
                    "semantic_type": c.semantic_type,
                    "pii": c.pii,
                }
                for c in km.columns_for(table)
            ],
            "confirmed_rules": [
                {"type": r.type, "columns": r.columns, "params": r.params}
                for r in km.rules_for(table)
            ],
        }
    context["relationships"] = [
        {
            "child_table": r.child_table,
            "child_columns": r.child_columns,
            "parent_table": r.parent_table,
            "parent_columns": r.parent_columns,
        }
        for r in km.relationships
        if r.child_table in tables and r.parent_table in tables
    ]
    return context


class BuildContextBlock:
    type = "build_context"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildContextConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        settings = get_settings()
        connection_id = ctx.run.trigger_payload["connection_id"]
        request = ctx.run.trigger_payload["request"]
        km = await _load_knowledge_map(ctx, connection_id)

        candidate_tables = sorted(
            km.tables.values(), key=lambda t: t.confidence, reverse=True
        )
        fallback = [t.table for t in candidate_tables[: settings.builder_max_tables]]

        table_list = "\n".join(f"- {t.table}: {t.description}" for t in candidate_tables)
        prompt = (
            _prompt("build_context.v1.md")
            .replace("{max_tables}", str(settings.builder_max_tables))
            .replace("{request}", request)
            .replace("{tables}", table_list)
        )
        schema = {
            "type": "object",
            "properties": {"tables": {"type": "array", "items": {"type": "string"}}},
            "required": ["tables"],
        }
        output = await _llm_json(
            ctx, tier="small", prompt=prompt, schema=schema, max_output_tokens=500,
            purpose="builder.build_context",
        )
        picked = fallback
        if output is not None:
            named = [t for t in output.get("tables", []) if t in km.tables]
            if named:
                picked = named[: settings.builder_max_tables]

        return StepResult(
            output=BuildContextOutput(
                tables=picked, schema_context=_schema_context(km, picked)
            ).model_dump()
        )


_build_context_block: Block = BuildContextBlock()


# ---- build_generate -----------------------------------------------------------------------


class BuildGenerateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildGenerateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: dict[str, Any]
    explanation: str
    assumptions: list[str]


NODE_SPEC_BUILD_GENERATE = register_node(
    NodeSpec(
        type="build_generate",
        kind="block",
        version=1,
        category="ai",
        display_name="Builder: generate workflow",
        description="A top-tier structured call producing {workflow, explanation, assumptions}.",
        side_effects="calls_model",
        config_model=BuildGenerateConfig,
        output_model=BuildGenerateOutput,
        example={},
        internal=True,
    )
)

GENERATE_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "workflow": {"type": "object"},
        "explanation": {"type": "string"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["workflow", "explanation", "assumptions"],
}

_FIXED_EXAMPLES: list[dict[str, Any]] = [
    {
        "request": "Tell me every morning how many orders came in yesterday",
        "workflow": {
            "schema_version": 1,
            "name": "Daily order count",
            "trigger": {"type": "schedule", "config": {"cron": "0 8 * * *", "timezone": "UTC"}},
            "nodes": [
                {
                    "id": "read",
                    "type": "db_read",
                    "version": 1,
                    "config": {
                        "sql": "SELECT count(*) AS n FROM public.orders WHERE created_at >= "
                        "now() - interval '1 day'",
                        "params": {},
                    },
                },
                {
                    "id": "notify",
                    "type": "notify",
                    "version": 1,
                    "config": {
                        "channel": "in_app",
                        "title": "Daily orders",
                        "message": "{{ read.rows[0].n }} orders came in yesterday.",
                    },
                },
            ],
            "edges": [{"from": "read", "to": "notify"}],
        },
    },
    {
        "request": "Follow up on orders stuck pending for a week",
        "workflow": {
            "schema_version": 1,
            "name": "Stuck orders follow-up",
            "trigger": {"type": "schedule", "config": {"cron": "0 9 * * *", "timezone": "UTC"}},
            "nodes": [
                {
                    "id": "find",
                    "type": "db_read",
                    "version": 1,
                    "config": {
                        "sql": "SELECT order_id FROM public.orders WHERE status = :status AND "
                        "created_at < now() - interval '7 days'",
                        "params": {"status": "pending"},
                    },
                },
                {"id": "loop", "type": "for_each", "version": 1, "config": {"items": "find.rows"}},
                {
                    "id": "message",
                    "type": "ai_step",
                    "version": 1,
                    "config": {
                        "task": "Write a short follow-up message.",
                        "inputs": {"order": "loop.item"},
                    },
                },
                {
                    "id": "notify",
                    "type": "notify",
                    "version": 1,
                    "config": {
                        "channel": "in_app",
                        "title": "Stuck orders",
                        "message": "Followed up on {{ find.row_count }} orders.",
                    },
                },
            ],
            "edges": [
                {"from": "find", "to": "loop"},
                {"from": "loop", "to": "message", "when": "each"},
                {"from": "loop", "to": "notify", "when": "done"},
            ],
        },
    },
    {
        "request": "Let me look up a customer's recent changes on demand",
        "workflow": {
            "schema_version": 1,
            "name": "Recent customer changes",
            "trigger": {
                "type": "manual",
                "config": {
                    "input_schema": {
                        "type": "object",
                        "properties": {"days": {"type": "integer"}},
                    }
                },
            },
            "nodes": [
                {
                    "id": "read",
                    "type": "db_read",
                    "version": 1,
                    "config": {
                        "sql": "SELECT customer_id, updated_at FROM public.customers WHERE "
                        "updated_at >= now() - (:days || ' days')::interval",
                        "params": {"days": {"path": "trigger.input.days"}},
                    },
                },
                {
                    "id": "notify",
                    "type": "notify",
                    "version": 1,
                    "config": {
                        "channel": "in_app",
                        "title": "Recent customer changes",
                        "message": "{{ read.row_count }} customers changed.",
                    },
                },
            ],
            "edges": [{"from": "read", "to": "notify"}],
        },
    },
]


def _node_catalog() -> list[dict[str, Any]]:
    return [
        {
            "type": spec.type,
            "category": spec.category,
            "description": spec.description,
            "config_schema": spec.config_model.model_json_schema(),
        }
        for spec in list_nodes()
        if not spec.internal
    ]


class BuildGenerateBlock:
    type = "build_generate"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildGenerateConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        request = ctx.run.trigger_payload["request"]
        schema_context = inputs.get("build_context", {}).get("schema_context", {})
        prompt = (
            _prompt("build_generate.v1.md")
            .replace("{catalog}", json.dumps(_node_catalog()))
            .replace("{schema}", json.dumps(schema_context, default=str))
            .replace("{examples}", json.dumps(_FIXED_EXAMPLES))
            .replace("{request}", request)
        )
        output = await _llm_json(
            ctx, tier="top", prompt=prompt, schema=GENERATE_RESPONSE_SCHEMA,
            max_output_tokens=4_000, purpose="builder.build_generate",
        )
        if output is None:
            output = {
                "workflow": {
                    "schema_version": 1,
                    "name": "Draft",
                    "trigger": {"type": "manual", "config": {}},
                    "nodes": [],
                    "edges": [],
                },
                "explanation": "The model was unavailable; a placeholder draft was created.",
                "assumptions": ["The model call failed; this is an empty placeholder."],
            }
        return StepResult(
            output=BuildGenerateOutput(
                workflow=output.get("workflow", {}),
                explanation=str(output.get("explanation", "")),
                assumptions=[str(a) for a in output.get("assumptions", [])],
            ).model_dump()
        )


_build_generate_block: Block = BuildGenerateBlock()


# ---- build_validate -----------------------------------------------------------------------


class BuildValidateConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildValidateOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid: bool
    errors: list[dict[str, str]]
    warnings: list[dict[str, str]]
    workflow: dict[str, Any]
    explanation: str
    assumptions: list[str]
    repairs: int


NODE_SPEC_BUILD_VALIDATE = register_node(
    NodeSpec(
        type="build_validate",
        kind="block",
        version=1,
        category="data",
        display_name="Builder: validate",
        description="validate() with the real, table-scoped SQL checker; up to "
        "BUILDER_MAX_REPAIRS repair rounds (R7.3).",
        side_effects="calls_model",
        config_model=BuildValidateConfig,
        output_model=BuildValidateOutput,
        example={},
        internal=True,
    )
)


def _issue_dicts(issues: list[Any]) -> list[dict[str, str]]:
    return [{"path": i.path, "code": i.code, "message": i.message} for i in issues]


class BuildValidateBlock:
    type = "build_validate"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildValidateConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        from core.workflows.validate import validate

        settings = get_settings()
        gen = inputs.get("build_generate", {})
        workflow = gen.get("workflow", {})
        explanation = gen.get("explanation", "")
        assumptions = list(gen.get("assumptions", []))

        _snapshot_id, _hash, snapshot = await ctx.db.get_schema_snapshot()
        checker = SnapshotSqlChecker(snapshot)
        report = await validate(workflow, sql_checker=checker)

        repairs = 0
        while not report.valid and repairs < settings.builder_max_repairs:
            prompt = (
                _prompt("build_repair.v1.md")
                .replace("{previous}", json.dumps(workflow, default=str))
                .replace("{errors}", json.dumps(_issue_dicts(report.errors)))
            )
            output = await _llm_json(
                ctx, tier="top", prompt=prompt, schema=GENERATE_RESPONSE_SCHEMA,
                max_output_tokens=4_000, purpose="builder.build_repair",
            )
            repairs += 1
            if output is None or not output.get("workflow"):
                break
            workflow = output["workflow"]
            explanation = str(output.get("explanation", explanation))
            assumptions = [str(a) for a in output.get("assumptions", assumptions)]
            report = await validate(workflow, sql_checker=checker)

        return StepResult(
            output=BuildValidateOutput(
                valid=report.valid,
                errors=_issue_dicts(report.errors),
                warnings=_issue_dicts(report.warnings),
                workflow=workflow,
                explanation=explanation,
                assumptions=assumptions,
                repairs=repairs,
            ).model_dump()
        )


_build_validate_block: Block = BuildValidateBlock()


# ---- build_lint ---------------------------------------------------------------------------


class BuildLintConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildLintOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workflow: dict[str, Any]
    lint_warnings: list[dict[str, str]]


NODE_SPEC_BUILD_LINT = register_node(
    NodeSpec(
        type="build_lint",
        kind="block",
        version=1,
        category="data",
        display_name="Builder: lint",
        description="lint_workflow() warnings; rewrites approval: auto to always (R7.4).",
        side_effects="none",
        config_model=BuildLintConfig,
        output_model=BuildLintOutput,
        example={},
        internal=True,
    )
)


class BuildLintBlock:
    type = "build_lint"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildLintConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        validated = inputs.get("build_validate", {})
        if not validated.get("valid", False):
            raise NonRetryableError(
                "the generated workflow failed validation after repairs; see the build_validate "
                "step's output for the last report and draft",
                code="validation_failed",
            )

        workflow = validated["workflow"]
        warnings: list[LintIssue] = []
        for i, node in enumerate(workflow.get("nodes", [])):
            if node.get("type") == "db_write" and node.get("config", {}).get("approval") == "auto":
                node["config"]["approval"] = "always"
                warnings.append(
                    LintIssue(
                        f"/nodes/{i}/config/approval",
                        "auto_approval_rewritten",
                        "approval: auto was rewritten to always",
                    )
                )
        warnings.extend(lint_workflow(workflow))

        return StepResult(
            output=BuildLintOutput(
                workflow=workflow,
                lint_warnings=[
                    {"path": w.path, "code": w.code, "message": w.message} for w in warnings
                ],
            ).model_dump()
        )


_build_lint_block: Block = BuildLintBlock()


# ---- build_review -------------------------------------------------------------------------


class BuildReviewConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildReviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    satisfies: bool
    concerns: list[str]


NODE_SPEC_BUILD_REVIEW = register_node(
    NodeSpec(
        type="build_review",
        kind="block",
        version=1,
        category="ai",
        display_name="Builder: review",
        description="One decide() boolean plus a short list of non-blocking concerns (R7.5).",
        side_effects="calls_model",
        config_model=BuildReviewConfig,
        output_model=BuildReviewOutput,
        example={},
        internal=True,
    )
)


class BuildReviewBlock:
    type = "build_review"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildReviewConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        request = ctx.run.trigger_payload["request"]
        workflow = inputs.get("build_lint", {}).get("workflow", {})
        satisfies = True
        try:
            decision = await ctx.llm.decide(
                input={"request": request, "workflow": workflow},
                questions=[
                    {
                        "id": "satisfies",
                        "prompt": "Does this workflow satisfy the user's request?",
                        "kind": "boolean",
                    }
                ],
            )
            choice = decision.get("decisions", {}).get("satisfies", {}).get("choice")
            satisfies = str(choice).lower() != "false"
        except Exception:  # noqa: BLE001 - review is advisory; never fails the build
            satisfies = True

        concerns: list[str] = []
        output = await _llm_json(
            ctx,
            tier="small",
            prompt=(
                "List up to 3 short, specific concerns a reviewer might have about this workflow "
                f"satisfying the request {request!r}. Respond with {{\"concerns\": [...]}}."
            ),
            schema={
                "type": "object",
                "properties": {"concerns": {"type": "array", "items": {"type": "string"}}},
                "required": ["concerns"],
            },
            max_output_tokens=300,
            purpose="builder.build_review",
        )
        if output is not None:
            concerns = [str(c) for c in output.get("concerns", [])][:3]

        return StepResult(
            output=BuildReviewOutput(satisfies=satisfies, concerns=concerns).model_dump()
        )


_build_review_block: Block = BuildReviewBlock()


# ---- build_persist ------------------------------------------------------------------------


class BuildPersistConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BuildPersistOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_id: str
    workflow_id: str
    explanation: str
    assumptions: list[str]
    warnings: list[dict[str, str]]
    review: dict[str, Any]


NODE_SPEC_BUILD_PERSIST = register_node(
    NodeSpec(
        type="build_persist",
        kind="block",
        version=1,
        category="data",
        display_name="Builder: persist",
        description="Creates the draft agent and workflow version 1 (R7.6).",
        side_effects="writes_database",
        config_model=BuildPersistConfig,
        output_model=BuildPersistOutput,
        example={},
        internal=True,
    )
)


class BuildPersistBlock:
    type = "build_persist"
    version = 1
    config_schema: builtins.type[BaseModel] = BuildPersistConfig

    async def run(self, ctx: StepContext, config: BaseModel, inputs: dict[str, Any]) -> StepResult:
        connection_id = ctx.run.trigger_payload["connection_id"]
        name = ctx.run.trigger_payload.get("name") or "Untitled agent"
        workflow = inputs.get("build_lint", {}).get("workflow", {})
        validated = inputs.get("build_validate", {})
        review = inputs.get("build_review", {})

        async def _write() -> dict[str, str]:
            async with session_scope() as session:
                connection = await session.get(Connection, connection_id)
                assert connection is not None, "connection vanished mid-build"
                agent_id = new_id("agt")
                workflow_id = new_id("wf")
                session.add(
                    Agent(
                        id=agent_id,
                        tenant_id=get_tenant_id(),
                        project_id=connection.project_id,
                        connection_id=connection_id,
                        name=name,
                        status="draft",
                        current_workflow_id=workflow_id,
                    )
                )
                session.add(
                    Workflow(
                        id=workflow_id,
                        tenant_id=get_tenant_id(),
                        agent_id=agent_id,
                        version=1,
                        schema_version=int(workflow.get("schema_version", 1)),
                        definition=workflow,
                        status="draft",
                    )
                )
                await session.commit()
                return {"agent_id": agent_id, "workflow_id": workflow_id}

        ids = await ctx.side_effect("build_persist", ctx.run.run_id, _write)
        return StepResult(
            output=BuildPersistOutput(
                agent_id=ids["agent_id"],
                workflow_id=ids["workflow_id"],
                explanation=validated.get("explanation", ""),
                assumptions=validated.get("assumptions", []),
                warnings=inputs.get("build_lint", {}).get("lint_warnings", []),
                review=review,
            ).model_dump()
        )


_build_persist_block: Block = BuildPersistBlock()
