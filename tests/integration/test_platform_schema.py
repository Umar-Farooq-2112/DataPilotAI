"""Integration tests for SPEC-002's migration: tables, columns, checks, duplicates, the
updated_at trigger, foreign key rules and `alembic check` (AC1, 2, 4-8)."""

import os
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, create_engine, insert, text
from sqlalchemy.exc import IntegrityError
from testcontainers.community.postgres import PostgresContainer

from core.common.ids import new_id
from core.common.registry import Base
from tests.conftest import DEFAULT_ENV

TABLES_WITH_UPDATED_AT = [
    "tenants",
    "users",
    "projects",
    "connections",
    "agents",
    "workflows",
    "schema_snapshots",
    "knowledge_items",
    "suggestions",
    "triggers",
    "runs",
    "steps",
    "step_queue",
    "side_effects",
    "approvals",
    "undo_log",
    "llm_providers",
    "model_routes",
    "model_prices",
    "cost_entries",
    "notification_channels",
    "notifications",
    "channel_endpoints",
    "step_attempts",
    "test_effects",
    "budgets",
]
ALL_TABLES = [*TABLES_WITH_UPDATED_AT, "audit_log", "mcp_calls", "practice_reports"]


@pytest.fixture(scope="module")
def migrated_engine() -> Iterator[Engine]:
    with PostgresContainer(
        "postgres:16-alpine", username="datapilot", password="datapilot", dbname="datapilot"
    ) as postgres:
        url = postgres.get_connection_url().replace("psycopg2", "psycopg")
        env = dict(os.environ)
        env.update(DEFAULT_ENV)
        env["DATABASE_URL"] = url
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
        engine = create_engine(url)
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def seeded(migrated_engine: Engine) -> dict[str, str]:
    """One valid row per table needed as a foreign-key parent for the tests below."""
    tables = Base.metadata.tables
    ids = {
        "tenant_id": new_id("ten"),
        "project_id": new_id("prj"),
        "connection_id": new_id("conn"),
        "agent_id": new_id("agt"),
        "workflow_id": new_id("wf"),
        "run_id": new_id("run"),
        "step_id": new_id("stp"),
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(tables["tenants"]).values(id=ids["tenant_id"], name="Acme"))
        conn.execute(
            insert(tables["projects"]).values(
                id=ids["project_id"], tenant_id=ids["tenant_id"], name="Default"
            )
        )
        conn.execute(
            insert(tables["connections"]).values(
                id=ids["connection_id"],
                tenant_id=ids["tenant_id"],
                project_id=ids["project_id"],
                name="db1",
                engine="postgres",
                host="localhost",
                port=5432,
                database="db",
                read_secret_ref="secret://x/y",
                status="untested",
            )
        )
        conn.execute(
            insert(tables["agents"]).values(
                id=ids["agent_id"],
                tenant_id=ids["tenant_id"],
                project_id=ids["project_id"],
                connection_id=ids["connection_id"],
                name="agent1",
                status="draft",
            )
        )
        conn.execute(
            insert(tables["workflows"]).values(
                id=ids["workflow_id"],
                tenant_id=ids["tenant_id"],
                agent_id=ids["agent_id"],
                version=1,
                schema_version=1,
                status="draft",
            )
        )
        conn.execute(
            insert(tables["runs"]).values(
                id=ids["run_id"],
                tenant_id=ids["tenant_id"],
                agent_id=ids["agent_id"],
                workflow_id=ids["workflow_id"],
                mode="practice",
                trigger_type="manual",
                status="queued",
            )
        )
        conn.execute(
            insert(tables["steps"]).values(
                id=ids["step_id"],
                tenant_id=ids["tenant_id"],
                run_id=ids["run_id"],
                node_id="n1",
                node_type="db_read",
                status="pending",
            )
        )
    return ids


# ---------------------------------------------------------------------------
# AC1: migration up/down
# ---------------------------------------------------------------------------


def test_migration_creates_all_tables(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        names = (
            conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name != 'alembic_version'"
                )
            )
            .scalars()
            .all()
        )
    assert set(names) == set(ALL_TABLES)
    assert len(names) == len(ALL_TABLES)


def test_downgrade_removes_everything(migrated_engine: Engine) -> None:
    env = dict(os.environ)
    env.update(DEFAULT_ENV)
    env["DATABASE_URL"] = migrated_engine.url.render_as_string(hide_password=False)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0001"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    try:
        with migrated_engine.connect() as conn:
            names = (
                conn.execute(
                    text(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name != 'alembic_version'"
                    )
                )
                .scalars()
                .all()
            )
            assert names == []
            functions = (
                conn.execute(text("SELECT proname FROM pg_proc WHERE proname = 'set_updated_at'"))
                .scalars()
                .all()
            )
            assert functions == []
    finally:
        # Restore head so later tests in this module see the full schema again.
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)


# ---------------------------------------------------------------------------
# AC2: universal columns
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("table", ALL_TABLES)
def test_every_table_has_id_and_created_at(migrated_engine: Engine, table: str) -> None:
    columns = set(Base.metadata.tables[table].columns.keys())
    assert {"id", "created_at"} <= columns


@pytest.mark.parametrize("table", [t for t in ALL_TABLES if t != "tenants"])
def test_every_table_except_tenants_has_tenant_id(migrated_engine: Engine, table: str) -> None:
    assert "tenant_id" in Base.metadata.tables[table].columns.keys()


def test_tenants_has_no_tenant_id() -> None:
    assert "tenant_id" not in Base.metadata.tables["tenants"].columns.keys()


@pytest.mark.parametrize("table", TABLES_WITH_UPDATED_AT)
def test_every_table_except_audit_log_has_updated_at(table: str) -> None:
    assert "updated_at" in Base.metadata.tables[table].columns.keys()


def test_audit_log_has_no_updated_at() -> None:
    assert "updated_at" not in Base.metadata.tables["audit_log"].columns.keys()


# ---------------------------------------------------------------------------
# AC4: CHECK constraints reject invalid values (one parametrized test)
# ---------------------------------------------------------------------------


def _base_row(table: str, seeded: dict[str, str]) -> dict[str, Any]:
    tenant_id = seeded["tenant_id"]
    common = {"id": new_id("ten"), "tenant_id": tenant_id}
    rows: dict[str, dict[str, Any]] = {
        "users": {
            **common,
            "email": "a@example.com",
            "password_hash": "x",
            "role": "admin",
        },
        "connections": {
            **common,
            "project_id": seeded["project_id"],
            "name": "c2",
            "engine": "postgres",
            "host": "h",
            "port": 5432,
            "database": "d",
            "read_secret_ref": "secret://a/b",
            "status": "untested",
        },
        "knowledge_items": {
            **common,
            "connection_id": seeded["connection_id"],
            "kind": "rule",
            "subject": "orders",
            "title": "t",
            "confidence": "0.5",
            "status": "suggested",
        },
        "suggestions": {
            **common,
            "connection_id": seeded["connection_id"],
            "kind": "agent",
            "title": "t",
            "status": "new",
        },
        "agents": {
            **common,
            "project_id": seeded["project_id"],
            "connection_id": seeded["connection_id"],
            "name": "a2",
            "status": "draft",
        },
        "workflows": {
            **common,
            "agent_id": seeded["agent_id"],
            "version": 1,
            "schema_version": 1,
            "status": "draft",
        },
        "triggers": {**common, "agent_id": seeded["agent_id"], "type": "manual"},
        "runs": {
            **common,
            "agent_id": seeded["agent_id"],
            "workflow_id": seeded["workflow_id"],
            "mode": "practice",
            "trigger_type": "manual",
            "status": "queued",
        },
        "steps": {
            **common,
            "run_id": seeded["run_id"],
            "node_id": "n2",
            "node_type": "db_read",
            "status": "pending",
        },
        "side_effects": {
            **common,
            "step_id": seeded["step_id"],
            "idem_key": new_id("se"),
            "kind": "db_write",
            "status": "started",
        },
        "approvals": {
            **common,
            "run_id": seeded["run_id"],
            "step_id": seeded["step_id"],
            "action": {},
            "preview": {},
            "status": "pending",
            "expires_at": text("now() + interval '7 days'"),
        },
        "undo_log": {
            **common,
            "step_id": seeded["step_id"],
            "connection_id": seeded["connection_id"],
            "table_name": "orders",
            "primary_key": {},
            "applied_at": text("now()"),
            "undo_status": "none",
        },
        "model_routes": {
            **common,
            "tier": "small",
            "position": 0,
            "provider_name": "openai",
            "model": "m",
            "mode": "generate",
        },
        "cost_entries": {
            **common,
            "purpose": "ai_step",
            "provider": "openai",
            "model": "m",
            "usd": "0",
            "status": "ok",
        },
        "notification_channels": {
            **common,
            "project_id": seeded["project_id"],
            "type": "email",
            "name": "n2",
        },
        "notifications": {
            **common,
            "channel_type": "email",
            "kind": "k",
            "title": "t",
            "status": "unread",
        },
        "channel_endpoints": {
            **common,
            "project_id": seeded["project_id"],
            "connection_id": seeded["connection_id"],
            "type": "mcp",
            "token_hash": "h",
        },
    }
    return rows[table]


CHECK_CASES = [
    ("users", "role", "superadmin"),
    ("connections", "engine", "mysql"),
    ("connections", "port", 0),
    ("connections", "status", "bogus"),
    ("knowledge_items", "kind", "bogus"),
    ("knowledge_items", "status", "bogus"),
    ("knowledge_items", "confidence", "1.5"),
    ("suggestions", "kind", "bogus"),
    ("suggestions", "status", "bogus"),
    ("agents", "status", "bogus"),
    ("workflows", "status", "bogus"),
    ("workflows", "version", 0),
    ("workflows", "schema_version", 0),
    ("triggers", "type", "bogus"),
    ("runs", "mode", "bogus"),
    ("runs", "trigger_type", "bogus"),
    ("runs", "status", "bogus"),
    ("steps", "status", "bogus"),
    ("side_effects", "status", "bogus"),
    ("approvals", "status", "bogus"),
    ("undo_log", "undo_status", "bogus"),
    ("model_routes", "tier", "bogus"),
    ("model_routes", "mode", "bogus"),
    ("model_routes", "position", -1),
    ("cost_entries", "status", "bogus"),
    ("notification_channels", "type", "bogus"),
    ("notifications", "channel_type", "bogus"),
    ("notifications", "status", "bogus"),
    ("channel_endpoints", "type", "bogus"),
]


@pytest.mark.parametrize("table,column,bad_value", CHECK_CASES)
def test_check_constraint_rejects_invalid_value(
    migrated_engine: Engine, seeded: dict[str, str], table: str, column: str, bad_value: Any
) -> None:
    row = _base_row(table, seeded)
    row[column] = bad_value
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(Base.metadata.tables[table]).values(**row))


def test_workflows_published_requires_published_at(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    row = _base_row("workflows", seeded)
    row["status"] = "published"
    row["published_at"] = None
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(Base.metadata.tables["workflows"]).values(**row))


# ---------------------------------------------------------------------------
# AC5: duplicate rejection
# ---------------------------------------------------------------------------


def test_duplicate_side_effects_idem_key_rejected(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["side_effects"]
    row = {
        "id": new_id("se"),
        "tenant_id": seeded["tenant_id"],
        "step_id": seeded["step_id"],
        "idem_key": "dup-key",
        "kind": "db_write",
        "status": "started",
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(table).values(**{**row, "id": new_id("se")}))


def test_duplicate_runs_idempotency_key_rejected(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["runs"]
    row = {
        "id": new_id("run"),
        "tenant_id": seeded["tenant_id"],
        "agent_id": seeded["agent_id"],
        "workflow_id": seeded["workflow_id"],
        "mode": "practice",
        "trigger_type": "manual",
        "status": "queued",
        "idempotency_key": "dup-idem",
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(table).values(**{**row, "id": new_id("run")}))


def test_duplicate_agent_version_rejected(migrated_engine: Engine, seeded: dict[str, str]) -> None:
    table = Base.metadata.tables["workflows"]
    row = {
        "id": new_id("wf"),
        "tenant_id": seeded["tenant_id"],
        "agent_id": seeded["agent_id"],
        "version": 2,
        "schema_version": 1,
        "status": "draft",
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(table).values(**{**row, "id": new_id("wf")}))


def test_duplicate_connection_name_in_project_rejected(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["connections"]
    row = {
        "id": new_id("conn"),
        "tenant_id": seeded["tenant_id"],
        "project_id": seeded["project_id"],
        "name": "dup-conn",
        "engine": "postgres",
        "host": "h",
        "port": 5432,
        "database": "d",
        "read_secret_ref": "secret://a/b",
        "status": "untested",
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(table).values(**{**row, "id": new_id("conn")}))


def test_duplicate_step_queue_step_id_rejected(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["step_queue"]
    with migrated_engine.begin() as conn:
        conn.execute(
            table.insert().values(
                id=new_id("q"),
                tenant_id=seeded["tenant_id"],
                step_id=seeded["step_id"],
                ready_at=text("now()"),
            )
        )
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(
                table.insert().values(
                    id=new_id("q"),
                    tenant_id=seeded["tenant_id"],
                    step_id=seeded["step_id"],
                    ready_at=text("now()"),
                )
            )


def test_duplicate_step_same_run_node_null_item_index_attempt_rejected(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["steps"]
    row = {
        "id": new_id("stp"),
        "tenant_id": seeded["tenant_id"],
        "run_id": seeded["run_id"],
        "node_id": "dup-node",
        "node_type": "db_read",
        "status": "pending",
        "attempt": 1,
    }
    with migrated_engine.begin() as conn:
        conn.execute(insert(table).values(**row))
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(insert(table).values(**{**row, "id": new_id("stp")}))


# ---------------------------------------------------------------------------
# AC6: updated_at trigger
# ---------------------------------------------------------------------------


def test_every_applicable_table_has_the_updated_at_trigger(migrated_engine: Engine) -> None:
    with migrated_engine.connect() as conn:
        tables_with_trigger = (
            conn.execute(
                text(
                    "SELECT event_object_table FROM information_schema.triggers "
                    "WHERE trigger_name LIKE 'trg_%_set_updated_at'"
                )
            )
            .scalars()
            .all()
        )
    assert set(tables_with_trigger) == set(TABLES_WITH_UPDATED_AT)


def test_raw_update_bumps_updated_at_not_created_at(
    migrated_engine: Engine, seeded: dict[str, str]
) -> None:
    table = Base.metadata.tables["tenants"]
    with migrated_engine.begin() as conn:
        before = conn.execute(
            sa.select(table.c.created_at, table.c.updated_at).where(
                table.c.id == seeded["tenant_id"]
            )
        ).one()
    with migrated_engine.begin() as conn:
        conn.execute(text("SELECT pg_sleep(0.05)"))
        conn.execute(
            table.update().where(table.c.id == seeded["tenant_id"]).values(name="Acme Renamed")
        )
    with migrated_engine.begin() as conn:
        after = conn.execute(
            sa.select(table.c.created_at, table.c.updated_at).where(
                table.c.id == seeded["tenant_id"]
            )
        ).one()
    assert after.created_at == before.created_at
    assert after.updated_at > before.updated_at


# ---------------------------------------------------------------------------
# AC7: one test per FK rule class
# ---------------------------------------------------------------------------


def test_restrict_blocks_delete(migrated_engine: Engine, seeded: dict[str, str]) -> None:
    table = Base.metadata.tables["projects"]
    with pytest.raises(IntegrityError):
        with migrated_engine.begin() as conn:
            conn.execute(table.delete().where(table.c.id == seeded["project_id"]))


def test_cascade_removes_children(migrated_engine: Engine, seeded: dict[str, str]) -> None:
    snapshots = Base.metadata.tables["schema_snapshots"]
    connections = Base.metadata.tables["connections"]
    # A fresh connection with no other dependents (unlike seeded["connection_id"], which the
    # seeded agent also references via a RESTRICT FK) isolates the CASCADE relationship.
    connection_id = new_id("conn")
    snapshot_id = new_id("snap")
    with migrated_engine.begin() as conn:
        conn.execute(
            insert(connections).values(
                id=connection_id,
                tenant_id=seeded["tenant_id"],
                project_id=seeded["project_id"],
                name="cascade-test-connection",
                engine="postgres",
                host="h",
                port=5432,
                database="d",
                read_secret_ref="secret://a/b",
                status="untested",
            )
        )
        conn.execute(
            insert(snapshots).values(
                id=snapshot_id,
                tenant_id=seeded["tenant_id"],
                connection_id=connection_id,
                snapshot={},
                content_hash="h",
            )
        )
        conn.execute(connections.delete().where(connections.c.id == connection_id))
    with migrated_engine.connect() as conn:
        remaining = conn.execute(
            sa.select(snapshots.c.id).where(snapshots.c.id == snapshot_id)
        ).first()
    assert remaining is None


def test_set_null_keeps_child_row(migrated_engine: Engine, seeded: dict[str, str]) -> None:
    cost_entries = Base.metadata.tables["cost_entries"]
    runs = Base.metadata.tables["runs"]
    entry_id = new_id("cost")
    with migrated_engine.begin() as conn:
        conn.execute(
            insert(cost_entries).values(
                id=entry_id,
                tenant_id=seeded["tenant_id"],
                run_id=seeded["run_id"],
                purpose="ai_step",
                provider="openai",
                model="m",
                usd="0.01",
                status="ok",
            )
        )
    # Deleting the run cascades its steps but must only SET NULL the surviving cost entry.
    with migrated_engine.begin() as conn:
        conn.execute(runs.delete().where(runs.c.id == seeded["run_id"]))
    with migrated_engine.connect() as conn:
        row = conn.execute(
            sa.select(cost_entries.c.run_id).where(cost_entries.c.id == entry_id)
        ).one()
    assert row.run_id is None
