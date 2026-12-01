"""The `_practice_prepare` node (R6): against a fake `ctx.db.create_practice_copy` (no engine, no
database) — it is the node's only path to the database, matching every other block's test
convention (`ctx.db` does the real work; the block just translates config <-> output)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.blocks.practice_prepare import (
    PracticePrepareBlock,
    PracticePrepareConfig,
    PracticePrepareOutput,
)


@dataclass
class FakeDb:
    result: dict[str, Any]
    calls: list[dict[str, Any]]

    async def create_practice_copy(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        return self.result


@dataclass
class FakeCtx:
    db: Any


def _fake_result() -> dict[str, Any]:
    return {
        "database_name": "dp_practice_01jx8z",
        "tables": ["public.orders"],
        "table_stats": [{"table": "public.orders", "row_count": 5, "subset": False}],
        "warnings": [],
        "total_rows": 5,
    }


async def test_run_delegates_to_ctx_db_and_returns_its_result() -> None:
    db = FakeDb(result=_fake_result(), calls=[])
    ctx = FakeCtx(db=db)
    config = PracticePrepareConfig(
        sql_statements=["SELECT * FROM orders"],
        max_tables=40,
        max_rows_per_table=50_000,
        max_rows_total=500_000,
    )
    result = await PracticePrepareBlock().run(ctx, config, {})
    output = PracticePrepareOutput.model_validate(result.output)
    assert output.database_name == "dp_practice_01jx8z"
    assert output.tables == ["public.orders"]
    assert output.total_rows == 5
    assert db.calls[0]["sql_statements"] == ["SELECT * FROM orders"]
    assert db.calls[0]["large_table_policy"] == "fail"


async def test_config_defaults_large_table_policy_to_fail() -> None:
    config = PracticePrepareConfig(max_tables=40, max_rows_per_table=1, max_rows_total=1)
    assert config.large_table_policy == "fail"
    assert config.llm_mode == "real"
    assert config.sql_statements == []
