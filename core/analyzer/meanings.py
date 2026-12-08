"""`kb_meanings` (SPEC-008 R5): one model call per table (columns batched above
`MAX_COLUMNS_PER_CALL`), producing a plain-English table description plus a semantic type and
description per column. The LLM only ever sees statistics and policy-allowed sample values -
`build_meanings_payload` is the one place that decides what crosses that boundary, and it treats
every value pulled from the database as data, never as instructions (the prompt file reinforces
this to the model itself; R6).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from core.analyzer import masking
from core.analyzer.profiling import ColumnProfile, TableProfile
from core.connectors.base import TableSnapshot

SamplePolicy = Literal["stats_only", "masked_pii", "raw"]
SemanticType = Literal[
    "id",
    "money",
    "quantity",
    "percentage",
    "status",
    "category",
    "timestamp",
    "date",
    "email",
    "phone",
    "name",
    "address",
    "url",
    "text",
    "boolean",
    "json",
    "other",
]
TableRole = Literal["fact", "dimension", "lookup", "log", "bridge", "other"]

MAX_COLUMNS_PER_CALL = 60
MAX_SAMPLE_VALUES_SENT = 5
PROMPT_PATH = Path(__file__).parent / "prompts" / "kb_meanings.v1.md"
#: WS6 (gateway-security research track) eval-only variant: Spotlighting-style datamarking
#: (Hines et al. 2024), compared against `PROMPT_PATH` by `tools/kb_eval/injection_eval.py` -
#: never the default (`infer_table_meanings` still uses `PROMPT_PATH` unless told otherwise).
DATAMARK_PROMPT_PATH = Path(__file__).parent / "prompts" / "kb_meanings.v2-datamark.md"
DATAMARK_OPEN = "⟦"  # "⟦" - chosen to be visually distinct and never occur in real data
DATAMARK_CLOSE = "⟧"  # "⟧"

RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "table": {
            "type": "object",
            "properties": {
                "description": {"type": "string"},
                "entity": {"type": "string"},
                "role": {
                    "type": "string",
                    "enum": ["fact", "dimension", "lookup", "log", "bridge", "other"],
                },
                "grain": {"type": "string"},
                "confidence": {"type": "number"},
            },
            "required": ["description", "entity", "role", "grain", "confidence"],
        },
        "columns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "semantic_type": {"type": "string", "enum": list(get_args(SemanticType))},
                    "unit": {"type": "string"},
                    "pii": {"type": "boolean"},
                    "enum_labels": {"type": "array", "items": {"type": "string"}},
                    "confidence": {"type": "number"},
                },
                "required": ["name", "description", "semantic_type", "pii", "confidence"],
            },
        },
    },
    "required": ["table", "columns"],
}


class TableMeaning(BaseModel):
    model_config = ConfigDict(frozen=True)

    description: str
    entity: str
    role: TableRole
    grain: str
    confidence: float
    evidence: list[str] = Field(default_factory=list)


class ColumnMeaning(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str
    semantic_type: SemanticType
    unit: str | None = None
    pii: bool
    enum_labels: list[str] | None = None
    confidence: float
    evidence: list[str] = Field(default_factory=list)


def batch_columns(
    columns: list[ColumnProfile], max_per_batch: int = MAX_COLUMNS_PER_CALL
) -> list[list[ColumnProfile]]:
    return [columns[i : i + max_per_batch] for i in range(0, len(columns), max_per_batch)]


def sample_values_for_policy(column: ColumnProfile, policy: SamplePolicy) -> list[str]:
    """What crosses into a model prompt or the UI for this column's sample values (R4/R5): empty
    under `stats_only`, masked under `masked_pii` when the column is judged PII-like, unmasked
    otherwise (including under `raw`, which the UI additionally warns about)."""
    values = column.sample_values[:MAX_SAMPLE_VALUES_SENT]
    return _masked_values_for_policy(column.name, values, policy)


def top_values_for_policy(column: ColumnProfile, policy: SamplePolicy) -> list[Any]:
    """Same policy/masking treatment as `sample_values_for_policy`, applied to `top_values` (R4).
    `top_values` are themselves real customer values (the most-frequent ones), so they are just as
    capable of leaking PII/secrets into a model prompt as `sample_values` - this must never be
    sent raw just because it's framed as a frequency statistic rather than a "sample". Unlike
    `sample_values` (always `str`), a numeric column's `top_values` are numbers, not strings - the
    masking check still runs (on a string view of the value), but a value that isn't judged
    PII-like is returned in its original type rather than coerced to `str`."""
    values = [v.value for v in column.top_values[:10]]
    return _masked_values_for_policy(column.name, values, policy)


def _masked_values_for_policy(
    column_name: str, values: list[Any], policy: SamplePolicy
) -> list[Any]:
    if policy == "stats_only":
        return []
    if policy == "raw":
        return values
    # masked_pii
    text_values = [str(v) for v in values]
    is_pii = masking.is_pii_like(column_name, text_values)
    if not is_pii:
        return values
    return [masking.mask_value(v) for v in text_values]


def build_meanings_payload(
    table: TableSnapshot, columns: list[ColumnProfile], *, sample_policy: SamplePolicy
) -> dict[str, Any]:
    """The DATA payload sent to the model: statistics plus policy-allowed samples only. Never
    includes raw sample values under `stats_only`, and never anything beyond `evidence` keys for
    anything that could expose a column's full raw values (R4/R5)."""
    return {
        "table": table.qualified_name,
        "columns": [
            {
                "name": c.name,
                "kind": c.kind,
                "null_rate": c.null_rate,
                "distinct_count": c.distinct_count,
                "top_values": top_values_for_policy(c, sample_policy),
                "sample_values": sample_values_for_policy(c, sample_policy),
                "min_length": c.min_length,
                "max_length": c.max_length,
                "mean": c.mean,
                "stddev": c.stddev,
            }
            for c in columns
        ],
    }


def datamark_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """WS6 eval-only: wraps every string sample/top value in `DATAMARK_OPEN`/`DATAMARK_CLOSE` so
    the datamark prompt variant can point at exactly those spans (Spotlighting, Hines et al.
    2024). Stats fields (null_rate, distinct_count, etc.) are untouched - only the free-text
    values that came from customer data are marked. Returns a new dict; `payload` is not mutated."""
    marked_columns = []
    for column in payload["columns"]:
        marked = dict(column)
        marked["sample_values"] = [
            f"{DATAMARK_OPEN}{v}{DATAMARK_CLOSE}" if isinstance(v, str) else v
            for v in column["sample_values"]
        ]
        marked["top_values"] = [
            f"{DATAMARK_OPEN}{v}{DATAMARK_CLOSE}" if isinstance(v, str) else v
            for v in column["top_values"]
        ]
        marked_columns.append(marked)
    return {**payload, "columns": marked_columns}


def parse_meanings_response(output: dict[str, Any]) -> tuple[TableMeaning, list[ColumnMeaning]]:
    table_meaning = TableMeaning(
        description=output["table"]["description"],
        entity=output["table"]["entity"],
        role=output["table"]["role"],
        grain=output["table"]["grain"],
        confidence=output["table"]["confidence"],
        evidence=["schema", "profile"],
    )
    column_meanings = [
        ColumnMeaning(
            name=c["name"],
            description=c["description"],
            semantic_type=c["semantic_type"],
            unit=c.get("unit"),
            pii=c["pii"],
            enum_labels=c.get("enum_labels"),
            confidence=c["confidence"],
            evidence=["stats"],
        )
        for c in output["columns"]
    ]
    return table_meaning, column_meanings


async def infer_table_meanings(
    llm: Any,
    table: TableSnapshot,
    profile: TableProfile,
    *,
    sample_policy: SamplePolicy,
    prompt_path: Path | None = None,
    datamark: bool = False,
) -> tuple[TableMeaning, list[ColumnMeaning]]:
    """One or more model calls (batched above `MAX_COLUMNS_PER_CALL`), merged into one table
    meaning (from the first batch) and the full column meaning list.

    `prompt_path`/`datamark` exist for WS6's injection-defense eval
    (`tools/kb_eval/injection_eval.py`), which compares the current prompt against a
    Spotlighting-style datamark variant on the same payload - both default to today's only
    behavior (`PROMPT_PATH`, no datamarking), so every other caller is unaffected."""
    path = prompt_path if prompt_path is not None else PROMPT_PATH
    prompt_template = path.read_text(encoding="utf-8")
    all_column_meanings: list[ColumnMeaning] = []
    table_meaning: TableMeaning | None = None

    for batch in batch_columns(profile.columns):
        payload = build_meanings_payload(table, batch, sample_policy=sample_policy)
        if datamark:
            payload = datamark_payload(payload)
        prompt = prompt_template.replace(
            "{data}", json.dumps(payload, default=str, separators=(",", ":"))
        )
        result = await llm.generate(
            "mid",
            prompt=prompt,
            response_schema=RESPONSE_SCHEMA,
            max_output_tokens=2048,
            purpose="analyzer.meanings",
        )
        batch_table_meaning, batch_columns_out = parse_meanings_response(result["output"])
        if table_meaning is None:
            table_meaning = batch_table_meaning
        all_column_meanings.extend(batch_columns_out)

    assert table_meaning is not None  # profile.columns is never empty for a real table
    return table_meaning, all_column_meanings


__all__ = [
    "SamplePolicy",
    "SemanticType",
    "TableRole",
    "MAX_COLUMNS_PER_CALL",
    "MAX_SAMPLE_VALUES_SENT",
    "RESPONSE_SCHEMA",
    "TableMeaning",
    "ColumnMeaning",
    "batch_columns",
    "sample_values_for_policy",
    "top_values_for_policy",
    "build_meanings_payload",
    "datamark_payload",
    "parse_meanings_response",
    "infer_table_meanings",
    "DATAMARK_PROMPT_PATH",
    "DATAMARK_OPEN",
    "DATAMARK_CLOSE",
]
