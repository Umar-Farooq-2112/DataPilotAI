"""A read-only, in-memory view of one connection's confirmed(-ish) knowledge map (R2), built from
`knowledge_items` rows of its latest snapshot. Templates (`core/builder/templates/`) only ever see
this view, never the ORM rows or a database connection directly.

R2's inputs: every `table_meaning`, `column_meaning`, `relationship` and `trend` item that is not
`rejected` (`suggested` or `confirmed`), and `rule` items that are `confirmed`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from core.analyzer.models import KnowledgeItem


@dataclass(frozen=True)
class TableMeaning:
    table: str
    description: str
    role: str
    confidence: float
    item_id: str = ""


@dataclass(frozen=True)
class ColumnMeaning:
    table: str
    column: str
    description: str
    semantic_type: str
    pii: bool
    confidence: float


@dataclass(frozen=True)
class RelationshipInfo:
    child_table: str
    child_columns: list[str]
    parent_table: str
    parent_columns: list[str]
    confidence: float


@dataclass(frozen=True)
class RuleInfo:
    table: str
    type: str
    columns: list[str]
    params: dict[str, Any]
    soft: bool
    confidence: float
    support: int
    violation_rate: float
    approximate: bool
    item_id: str = ""


@dataclass(frozen=True)
class TrendInfo:
    table: str
    timestamp_column: str
    approximate: bool


@dataclass(frozen=True)
class KnowledgeMap:
    connection_id: str
    snapshot_id: str | None
    tables: dict[str, TableMeaning] = field(default_factory=dict)
    columns: dict[str, list[ColumnMeaning]] = field(default_factory=dict)  # by table
    relationships: list[RelationshipInfo] = field(default_factory=list)
    rules: dict[str, list[RuleInfo]] = field(default_factory=dict)  # by table
    trends: dict[str, TrendInfo] = field(default_factory=dict)  # by table
    # Not from knowledge_items (SPEC-008 doesn't model primary keys): filled in from the schema
    # snapshot by whoever builds this map (`core/blocks/builder_nodes.py`), so templates that write
    # or look up a single row (`stuck_status_followup`, `status_update_tool`, `entity_lookup_tool`)
    # have a real primary key instead of guessing `id`.
    primary_keys: dict[str, tuple[str, ...]] = field(default_factory=dict)
    writable_tables: frozenset[str] = frozenset()

    def primary_key(self, table: str) -> tuple[str, ...] | None:
        return self.primary_keys.get(table)

    def is_writable(self, table: str) -> bool:
        return table in self.writable_tables

    def columns_for(self, table: str) -> list[ColumnMeaning]:
        return self.columns.get(table, [])

    def rules_for(self, table: str) -> list[RuleInfo]:
        return self.rules.get(table, [])

    def non_pii_columns(self, table: str) -> list[str]:
        """Column names not marked `pii: true` (R3: "exclude columns marked `pii: true` from tool
        outputs and `ai_step` inputs by default")."""
        return [c.column for c in self.columns_for(table) if not c.pii]

    def columns_of_type(self, table: str, semantic_type: str) -> list[ColumnMeaning]:
        return [c for c in self.columns_for(table) if c.semantic_type == semantic_type]

    def timestamp_column(self, table: str) -> str | None:
        trend = self.trends.get(table)
        if trend is not None:
            return trend.timestamp_column
        timestamps = self.columns_of_type(table, "timestamp") or self.columns_of_type(table, "date")
        return timestamps[0].column if timestamps else None

    def money_column(self, table: str) -> str | None:
        money = self.columns_of_type(table, "money")
        return money[0].column if money else None

    def rule_for_column(self, table: str, column: str, rule_type: str) -> RuleInfo | None:
        for rule in self.rules_for(table):
            if rule.type == rule_type and column in rule.columns:
                return rule
        return None


def build_knowledge_map(
    connection_id: str,
    snapshot_id: str | None,
    items: Sequence[KnowledgeItem],
    *,
    primary_keys: dict[str, tuple[str, ...]] | None = None,
    writable_tables: frozenset[str] = frozenset(),
) -> KnowledgeMap:
    tables: dict[str, TableMeaning] = {}
    columns: dict[str, list[ColumnMeaning]] = {}
    relationships: list[RelationshipInfo] = []
    rules: dict[str, list[RuleInfo]] = {}
    trends: dict[str, TrendInfo] = {}

    for item in items:
        if item.kind == "rule":
            if item.status != "confirmed":
                continue
        elif item.status == "rejected":
            continue

        if item.kind == "table_meaning":
            tables[item.subject] = TableMeaning(
                table=item.subject,
                description=item.body.get("description", ""),
                role=item.body.get("role", "other"),
                confidence=float(item.confidence),
                item_id=item.id,
            )
        elif item.kind == "column_meaning":
            table, _, column = item.subject.rpartition(".")
            columns.setdefault(table, []).append(
                ColumnMeaning(
                    table=table,
                    column=column,
                    description=item.body.get("description", ""),
                    semantic_type=item.body.get("semantic_type", "other"),
                    pii=bool(item.body.get("pii", False)),
                    confidence=float(item.confidence),
                )
            )
        elif item.kind == "relationship":
            child_table, parent_table = _relationship_tables(item.subject)
            relationships.append(
                RelationshipInfo(
                    child_table=child_table,
                    child_columns=item.body.get("child_columns", []),
                    parent_table=parent_table,
                    parent_columns=item.body.get("parent_columns", []),
                    confidence=float(item.confidence),
                )
            )
        elif item.kind == "rule":
            table = item.body.get("table", "")
            rules.setdefault(table, []).append(
                RuleInfo(
                    table=table,
                    type=item.body.get("type", ""),
                    columns=item.body.get("columns", []),
                    params=item.body.get("params", {}),
                    soft=bool(item.body.get("soft", False)),
                    confidence=float(item.confidence),
                    support=int(item.evidence.get("support", 0)),
                    violation_rate=float(item.evidence.get("violation_rate", 0.0)),
                    approximate=bool(item.evidence.get("approximate", False)),
                    item_id=item.id,
                )
            )
        elif item.kind == "trend":
            table = item.subject
            trends[table] = TrendInfo(
                table=table,
                timestamp_column=item.body.get("timestamp_column", ""),
                approximate=bool(item.evidence.get("approximate", False)),
            )

    return KnowledgeMap(
        connection_id=connection_id,
        snapshot_id=snapshot_id,
        tables=tables,
        columns=columns,
        relationships=relationships,
        rules=rules,
        trends=trends,
        primary_keys=primary_keys or {},
        writable_tables=writable_tables,
    )


def _relationship_tables(subject: str) -> tuple[str, str]:
    # `relationship_subject` is "child(cols)->parent(cols)"; the persisted body has no separate
    # "child_table"/"parent_table" keys, so the bare table names are parsed back out of it.
    arrow = subject.find("->")
    if arrow == -1:
        return "", ""
    child_part = subject[:arrow]
    parent_part = subject[arrow + 2 :]
    child_table = child_part[: child_part.find("(")] if "(" in child_part else child_part
    parent_table = parent_part[: parent_part.find("(")] if "(" in parent_part else parent_part
    return child_table, parent_table


__all__ = [
    "TableMeaning",
    "ColumnMeaning",
    "RelationshipInfo",
    "RuleInfo",
    "TrendInfo",
    "KnowledgeMap",
    "build_knowledge_map",
]
