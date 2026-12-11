"""Dev tool: runs WS4 fixture `tool_prompt`s through `synthesize_tools` (the draft-tools route's
call) with NO saving, printing what the drafter produced. Run inside the api container:
`python -m tools.e2e.draft_prompts --connection NAME
--fixtures tests/evals/fixtures/ws4_tasks/X.json [--tenant-id ten_...] ID...`.
Needs only the container's DATABASE/LLM settings; prints no secrets."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

import core.common.registry  # noqa: F401 (registers every table so cost-ledger writes resolve)
from core.channels.mcp.synthesize import synthesize_tools
from core.common.db import get_session_factory
from core.common.tenancy import tenant_context
from core.connectors.models import Connection
from core.llm_gateway import get_gateway


async def _amain(
    connection_name: str, fixtures: Path, ids: list[str], tenant_id: str | None
) -> int:
    raw = await asyncio.to_thread(fixtures.read_text, encoding="utf-8")
    tasks = {t["id"]: t for t in json.loads(raw)["tasks"]}
    async with get_session_factory()() as session:
        # Tenant is read off the connection row itself (RLS-free lookup by name), then pinned.
        stmt = select(Connection).where(Connection.name == connection_name)
        if tenant_id:
            stmt = stmt.where(Connection.tenant_id == tenant_id)
        connection = (await session.execute(stmt)).scalars().first()
        if connection is None:
            print(f"no connection named {connection_name!r}")
            return 1
        with tenant_context(connection.tenant_id):
            for task_id in ids or list(tasks):
                print(f"=== {task_id}")
                result = await synthesize_tools(
                    session,
                    get_gateway(),
                    connection=connection,
                    prompt=tasks[task_id]["tool_prompt"],
                    tenant_id=connection.tenant_id,
                    tables=None,
                    existing_endpoint=None,
                )
                for g in result.tools:
                    s = g.spec
                    print(f"tool {s.name} [{s.kind}] tables={list(s.tables)}")
                    print(f"  sql: {s.sql or [st.sql for st in s.steps]}")
                    print(f"  effects: {s.effects}")
                for f in result.failed:
                    print(f"FAILED {f.intent}: {f.error}")
                if result.message:
                    print(f"message: {result.message}")
                if not result.tools:
                    print("(no tool)")
            await session.rollback()  # draft only: never persist anything
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--connection", required=True)
    ap.add_argument("--fixtures", type=Path, required=True)
    ap.add_argument("--tenant-id")
    ap.add_argument("ids", nargs="*")
    a = ap.parse_args()
    return asyncio.run(_amain(a.connection, a.fixtures, a.ids, a.tenant_id))


if __name__ == "__main__":
    raise SystemExit(main())
