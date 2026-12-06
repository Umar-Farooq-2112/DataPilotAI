"""SPEC-018 R4 / AC6: `kb_persist`'s markdown summary is rendered purely from the upstream node
outputs already in memory - a pure function, so it cannot reach a customer database."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from core.analyzer import nodes
from core.analyzer.persist import render_summary_markdown


def _inputs() -> dict[str, Any]:
    return {
        "meanings": {
            "meanings": [
                {
                    "table": "public.orders",
                    "table_meaning": {
                        "description": "Customer orders.",
                        "entity": "order",
                        "role": "fact",
                        "grain": "one row per order",
                        "confidence": 0.9,
                    },
                    "column_meanings": [
                        {
                            "name": "email",
                            "description": "Buyer email.",
                            "semantic_type": "email",
                            "pii": True,
                            "confidence": 0.95,
                        },
                        {
                            "name": "status",
                            "description": "Order state.",
                            "semantic_type": "category",
                            "pii": False,
                            "confidence": 0.8,
                        },
                    ],
                }
            ]
        },
        "relationships": {
            "relationships": [
                {
                    "child_table": "public.orders",
                    "child_columns": ["customer_id"],
                    "parent_table": "public.customers",
                    "parent_columns": ["id"],
                    "source": "inferred",
                    "confidence": 0.87,
                }
            ]
        },
        "rules": {
            "rules": [
                {
                    "table": "public.orders",
                    "type": "allowed_values",
                    "columns": ["status"],
                    "explanation": "Status is always one of new, paid or shipped.",
                },
                {
                    "table": "public.orders",
                    "type": "not_null",
                    "columns": ["id"],
                    "explanation": None,
                },
            ]
        },
        "trends": {
            "trends": [
                {
                    "table": "public.orders",
                    "timestamp_column": "created_at",
                    "approximate": False,
                    "monthly_counts": [
                        {"period": "2026-10-01", "value": 100.0},
                        {"period": "2026-11-01", "value": 120.0},
                    ],
                    "top_values": {"email": [{"value": "secret@example.com", "share": 0.5}]},
                    "growth_month_over_month_pct": 20.0,
                    "growth_week_over_week_pct": None,
                }
            ]
        },
    }


def test_summary_covers_every_section() -> None:
    md = render_summary_markdown(_inputs())
    assert md.startswith("# ")
    for heading in ("## Tables", "## Relationships", "## Business rules", "## Trends"):
        assert heading in md
    assert "### public.orders" in md
    assert "fact" in md and "one row per order" in md and "Customer orders." in md
    assert "`email`" in md and "PII" in md and "Buyer email." in md
    assert "public.orders(customer_id)->public.customers(id)" in md and "0.87" in md
    assert "Status is always one of new, paid or shipped." in md
    assert "created_at" in md and "+20.0%" in md and "120" in md


def test_rules_without_explanation_are_skipped() -> None:
    assert "not_null" not in render_summary_markdown(_inputs())


def test_top_values_are_not_copied_into_the_summary() -> None:
    assert "secret@example.com" not in render_summary_markdown(_inputs())


def test_empty_inputs_still_render_a_document() -> None:
    md = render_summary_markdown({})
    assert md.startswith("# ")
    assert "No tables" in md


class _NoCustomerDb:
    """`ctx.db` stand-in: any use of the customer-database gateway fails the test (AC6)."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"kb_persist touched ctx.db.{name}")


async def test_kb_persist_stores_the_summary_without_touching_the_customer_db(
    monkeypatch: Any,
) -> None:
    captured: dict[str, Any] = {}

    async def fake_persist(session: Any, **kwargs: Any) -> dict[str, int]:
        captured.update(kwargs)
        return {"suggested": len(kwargs["candidates"])}

    @asynccontextmanager
    async def fake_session_scope() -> AsyncIterator[Any]:
        async def commit() -> None:
            return None

        yield SimpleNamespace(commit=commit)

    async def side_effect(name: str, key: str, fn: Any) -> Any:
        return await fn()

    monkeypatch.setattr(nodes.persist, "persist_knowledge_map", fake_persist)
    monkeypatch.setattr(nodes, "session_scope", fake_session_scope)
    ctx = SimpleNamespace(
        db=_NoCustomerDb(),
        side_effect=side_effect,
        run=SimpleNamespace(run_id="run_1", trigger_payload={"connection_id": "conn_1"}),
    )
    inputs = {**_inputs(), "snapshot": {"snapshot_id": "snap_1"}}
    inputs["rules"] = {"rules": []}  # rule candidates need full evidence; not under test here

    await nodes.KbPersistBlock().run(ctx, nodes.KbPersistConfig(), inputs)  # type: ignore[arg-type]

    assert captured["snapshot_id"] == "snap_1"
    assert "## Tables" in captured["summary_markdown"]
    assert "Customer orders." in captured["summary_markdown"]
