"""Shared test helpers for `tests/unit/builder/*` (SPEC-011)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.connectors.base import ColumnMeta, ResultSet


@dataclass
class FakeExecutor:
    """A `core.analyzer.queries.QueryExecutor` double: queues rows for each call in order."""

    rows_queue: list[list[list[Any]]] = field(default_factory=list)
    columns_queue: list[list[str]] = field(default_factory=list)
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        self.calls.append((sql, dict(params)))
        rows = self.rows_queue.pop(0) if self.rows_queue else []
        names = self.columns_queue.pop(0) if self.columns_queue else [f"c{i}" for i in range(
            len(rows[0]) if rows else 0
        )]
        return ResultSet(
            columns=tuple(ColumnMeta(name=n, type="text") for n in names),
            rows=rows,
            row_count=len(rows),
            truncated=False,
            duration_ms=1.0,
        )
