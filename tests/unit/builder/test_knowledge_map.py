"""Unit tests for `core/builder/knowledge_map.py` (SPEC-011 R2)."""

from core.analyzer.models import KnowledgeItem
from core.builder.knowledge_map import build_knowledge_map


def _item(**kwargs: object) -> KnowledgeItem:
    defaults: dict[str, object] = {
        "body": {},
        "evidence": {},
        "confidence": 0.9,
        "status": "confirmed",
    }
    defaults.update(kwargs)
    return KnowledgeItem(**defaults)


def test_rejected_non_rule_items_are_excluded() -> None:
    items = [
        _item(
            kind="table_meaning", subject="public.orders", status="rejected", body={"role": "fact"}
        ),
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    assert "public.orders" not in km.tables


def test_suggested_non_rule_items_are_included() -> None:
    items = [
        _item(
            kind="table_meaning",
            subject="public.orders",
            status="suggested",
            body={"description": "Orders", "role": "fact"},
        )
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    assert km.tables["public.orders"].role == "fact"


def test_only_confirmed_rules_are_included() -> None:
    items = [
        _item(
            kind="rule",
            subject="r1",
            status="suggested",
            body={"type": "not_null", "table": "public.orders", "columns": ["id"]},
        ),
        _item(
            kind="rule",
            subject="r2",
            status="confirmed",
            body={"type": "not_null", "table": "public.orders", "columns": ["email"]},
        ),
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    assert len(km.rules_for("public.orders")) == 1
    assert km.rules_for("public.orders")[0].columns == ["email"]


def test_column_meaning_split_into_table_and_column() -> None:
    items = [
        _item(
            kind="column_meaning",
            subject="public.orders.email",
            status="confirmed",
            body={"description": "Email", "semantic_type": "email", "pii": True},
        )
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    cols = km.columns_for("public.orders")
    assert cols[0].column == "email"
    assert cols[0].pii is True


def test_non_pii_columns_excludes_pii_flagged_columns() -> None:
    items = [
        _item(
            kind="column_meaning",
            subject="public.orders.email",
            status="confirmed",
            body={"semantic_type": "email", "pii": True},
        ),
        _item(
            kind="column_meaning",
            subject="public.orders.total",
            status="confirmed",
            body={"semantic_type": "money", "pii": False},
        ),
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    assert km.non_pii_columns("public.orders") == ["total"]


def test_relationship_tables_parsed_from_subject() -> None:
    items = [
        _item(
            kind="relationship",
            subject="public.orders(customer_id)->public.customers(id)",
            status="confirmed",
            body={"child_columns": ["customer_id"], "parent_columns": ["id"]},
        )
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    rel = km.relationships[0]
    assert rel.child_table == "public.orders"
    assert rel.parent_table == "public.customers"


def test_timestamp_column_prefers_trend_then_column_meaning() -> None:
    items = [
        _item(
            kind="trend",
            subject="public.orders",
            status="confirmed",
            body={"timestamp_column": "created_at"},
            evidence={"approximate": False},
        )
    ]
    km = build_knowledge_map("conn_1", "snap_1", items)
    assert km.timestamp_column("public.orders") == "created_at"


def test_primary_key_and_writable_come_from_constructor_not_items() -> None:
    km = build_knowledge_map(
        "conn_1",
        "snap_1",
        [],
        primary_keys={"public.orders": ("id",)},
        writable_tables=frozenset({"public.orders"}),
    )
    assert km.primary_key("public.orders") == ("id",)
    assert km.is_writable("public.orders")
    assert not km.is_writable("public.customers")
