"""Connection management: create/list/get/delete, the connection test, schema snapshots and the
read-only query endpoint (SPEC-005 R2, R4, R8, R9, R10).

**Ambiguity resolved (see the spec's "no migration expected"):** the `connections` table
(SPEC-002) has no `read_user`/`write_user` columns, only `read_secret_ref`/`write_secret_ref`. To
avoid a schema change, each secret value stores both the login name and its password as JSON
(`{"username": ..., "password": ...}`), not just the password. This keeps the contract "no
migration expected" while still letting the connector know which role to connect as.
"""

import hashlib
import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.analyzer.models import SchemaSnapshot as SchemaSnapshotRow
from core.common.audit import record_audit
from core.common.ids import new_id
from core.common.secrets import Secret, SecretNotFound, SecretsDecryptError, SecretsStore
from core.common.settings import Settings, get_settings
from core.common.tenancy import get_tenant_id, tenant_select
from core.connectors.base import Limits, ResultSet, SchemaSnapshot
from core.connectors.models import Connection
from core.connectors.postgres import checks as pg_checks
from core.connectors.postgres import practice_copy as pg_practice_copy
from core.connectors.postgres.connector import PostgresConnectionConfig, PostgresConnector
from core.db_gateway.validator import SqlRejected, validate_sql
from core.workflows.models import Agent

SSL_MODES = ("disable", "require", "verify-full")


class ConnectionNotFound(LookupError):
    """No connection with the given id in this tenant."""


class ConnectionHasAgents(RuntimeError):
    """Raised by `delete_connection` when one or more agents still reference the connection."""


class ConnectionCredentialsUnavailable(RuntimeError):
    """Raised when a connection's stored login secret can't be read (missing from the secrets
    store, or undecryptable with the configured master key) -- never when the customer database
    itself is unreachable, which is a different, connector-level failure."""


def _secret_ref(connection_id: str, kind: str) -> str:
    # IDs are ULIDs (Crockford base32, uppercase); secret refs only allow `[a-z0-9_-]` (R8), so
    # the id is lowercased here -- every call site goes through this one function, so writes and
    # reads always agree on the same ref.
    return f"secret://connections/{connection_id.lower()}/{kind}"


def _encode_login(username: str, password: str) -> str:
    return json.dumps({"username": username, "password": password})


def _decode_login(raw: str) -> tuple[str, str]:
    data = json.loads(raw)
    return data["username"], data["password"]


@dataclass(frozen=True)
class NewConnectionInput:
    project_id: str
    name: str
    host: str
    port: int
    database: str
    ssl_mode: str
    read_user: str
    read_password: str
    write_user: str | None = None
    write_password: str | None = None
    ssl_root_cert: str | None = None


async def create_connection(
    session: AsyncSession, secrets: SecretsStore, data: NewConnectionInput, *, actor: str
) -> Connection:
    connection_id = new_id("conn")

    read_ref = _secret_ref(connection_id, "read")
    await secrets.put(read_ref, _encode_login(data.read_user, data.read_password))

    write_ref: str | None = None
    if data.write_user is not None:
        write_ref = _secret_ref(connection_id, "write")
        await secrets.put(write_ref, _encode_login(data.write_user, data.write_password or ""))

    cert_ref: str | None = None
    if data.ssl_root_cert:
        cert_ref = _secret_ref(connection_id, "ssl_root_cert")
        await secrets.put(cert_ref, data.ssl_root_cert)

    connection = Connection(
        id=connection_id,
        tenant_id=get_tenant_id(),
        project_id=data.project_id,
        name=data.name,
        engine="postgres",
        host=data.host,
        port=data.port,
        database=data.database,
        ssl_mode=data.ssl_mode,
        read_secret_ref=read_ref,
        write_secret_ref=write_ref,
        status="untested",
    )
    session.add(connection)
    await session.flush()
    await record_audit(
        session,
        actor=actor,
        action="connection.create",
        subject_type="connection",
        subject_id=connection_id,
        details={"name": data.name, "host": data.host, "database": data.database},
    )
    _ = cert_ref  # stored; nothing further to record (never logged, per R10)
    return connection


@dataclass(frozen=True)
class UpdateConnectionInput:
    """Every field is optional: only the ones given are changed (PATCH semantics), so renewing an
    expired password doesn't require resending the host, port or every other field too."""

    name: str | None = None
    host: str | None = None
    port: int | None = None
    database: str | None = None
    ssl_mode: str | None = None
    read_user: str | None = None
    read_password: str | None = None
    write_user: str | None = None
    write_password: str | None = None
    ssl_root_cert: str | None = None
    remove_write_login: bool = False


async def update_connection(
    session: AsyncSession,
    secrets: SecretsStore,
    connection_id: str,
    data: UpdateConnectionInput,
    *,
    actor: str,
) -> Connection:
    connection = await get_connection(session, connection_id)
    changed_fields: list[str] = []

    for field, value in (
        ("name", data.name),
        ("host", data.host),
        ("port", data.port),
        ("database", data.database),
        ("ssl_mode", data.ssl_mode),
    ):
        if value is not None:
            setattr(connection, field, value)
            changed_fields.append(field)

    if data.read_user is not None or data.read_password is not None:
        current_user, current_password = _decode_login(
            (await _get_login_secret(secrets, connection.read_secret_ref, kind="read")).reveal()
        )
        username = data.read_user if data.read_user is not None else current_user
        password = data.read_password if data.read_password is not None else current_password
        await secrets.put(connection.read_secret_ref, _encode_login(username, password))
        changed_fields.append("read_login")

    if data.remove_write_login:
        if connection.write_secret_ref is not None:
            await secrets.delete(connection.write_secret_ref)
            connection.write_secret_ref = None
            changed_fields.append("write_login")
    elif data.write_user is not None or data.write_password is not None:
        current_user, current_password = "", ""
        if connection.write_secret_ref is not None:
            current_user, current_password = _decode_login(
                (
                    await _get_login_secret(secrets, connection.write_secret_ref, kind="write")
                ).reveal()
            )
        else:
            connection.write_secret_ref = _secret_ref(connection.id, "write")
        username = data.write_user if data.write_user is not None else current_user
        password = data.write_password if data.write_password is not None else current_password
        await secrets.put(connection.write_secret_ref, _encode_login(username, password))
        changed_fields.append("write_login")

    if data.ssl_root_cert is not None:
        cert_ref = _secret_ref(connection.id, "ssl_root_cert")
        if data.ssl_root_cert == "":
            if await secrets.exists(cert_ref):
                await secrets.delete(cert_ref)
        else:
            await secrets.put(cert_ref, data.ssl_root_cert)
        changed_fields.append("ssl_root_cert")

    if changed_fields:
        # Any edit invalidates the last test result (R4/R9): a changed host, credential or port
        # must be re-tested before the connection can be trusted again.
        connection.status = "untested"
        connection.last_error = None
        await session.flush()
        await record_audit(
            session,
            actor=actor,
            action="connection.update",
            subject_type="connection",
            subject_id=connection_id,
            details={"fields": changed_fields},  # never the values themselves (R10)
        )
    return connection


async def list_connections(session: AsyncSession) -> list[Connection]:
    result = await session.execute(tenant_select(Connection).order_by(Connection.name))
    return list(result.scalars().all())


async def get_connection(session: AsyncSession, connection_id: str) -> Connection:
    result = await session.execute(tenant_select(Connection).where(Connection.id == connection_id))
    connection = result.scalars().first()
    if connection is None:
        raise ConnectionNotFound(connection_id)
    return connection


async def delete_connection(
    session: AsyncSession, secrets: SecretsStore, connection_id: str, *, actor: str
) -> None:
    connection = await get_connection(session, connection_id)
    agent_count = (
        await session.execute(select(Agent.id).where(Agent.connection_id == connection_id).limit(1))
    ).first()
    if agent_count is not None:
        raise ConnectionHasAgents(connection_id)

    for ref in (connection.read_secret_ref, connection.write_secret_ref):
        if ref:
            await secrets.delete(ref)
    await secrets.delete(_secret_ref(connection_id, "ssl_root_cert"))  # no-op if absent

    await session.delete(connection)
    await record_audit(
        session,
        actor=actor,
        action="connection.delete",
        subject_type="connection",
        subject_id=connection_id,
        details={"name": connection.name},
    )


async def _materialize_root_cert(connection_id: str, pem_text: str) -> str:
    """Writes the stored PEM text to a file (psycopg's `sslrootcert` wants a path, not text)."""
    directory = Path(tempfile.gettempdir()) / "datapilot-ssl-roots"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{connection_id}.pem"
    path.write_text(pem_text, encoding="utf-8")
    return str(path)


async def _get_login_secret(secrets: SecretsStore, ref: str, *, kind: str) -> Secret:
    """Wraps `secrets.get` so a missing or undecryptable login secret becomes a clear, typed
    `ConnectionCredentialsUnavailable` instead of leaking `SecretNotFound`/`SecretsDecryptError`
    (a bare `KeyError`/`RuntimeError`) up to callers that don't know this module's internals."""
    try:
        return await secrets.get(ref)
    except (SecretNotFound, SecretsDecryptError) as exc:
        raise ConnectionCredentialsUnavailable(
            f"this connection's stored {kind} login could not be read ({exc.__class__.__name__}); "
            "re-test the connection after re-entering its credentials, or delete and recreate it"
        ) from exc


async def build_read_only_connector(
    secrets: SecretsStore, connection: Connection
) -> PostgresConnector:
    """SPEC-012 R9: a connector built from the read login **only** — the write secret is never
    requested, let alone loaded, even if the connection has one. Used for practice-copy source
    reads (`core/engine/dbcontext.py`'s `create_practice_copy`), which must never touch
    `write_secret_ref`."""
    read_secret = await _get_login_secret(secrets, connection.read_secret_ref, kind="read")
    read_user, read_password = _decode_login(read_secret.reveal())
    config = PostgresConnectionConfig(
        connection_id=connection.id,
        host=connection.host,
        port=connection.port,
        dbname=connection.database,
        ssl_mode=connection.ssl_mode,
        read_user=read_user,
        read_password=read_password,
    )
    return PostgresConnector(config)


async def build_connector(
    secrets: SecretsStore, connection: Connection, *, login: str = "both"
) -> PostgresConnector:
    """Builds a `PostgresConnector` for `connection`. Credentials come from the secrets store,
    never from the `connections` row itself (R2)."""
    read_secret = await _get_login_secret(secrets, connection.read_secret_ref, kind="read")
    read_user, read_password = _decode_login(read_secret.reveal())

    write_user: str | None = None
    write_password: str | None = None
    if connection.write_secret_ref:
        write_secret = await _get_login_secret(secrets, connection.write_secret_ref, kind="write")
        write_user, write_password = _decode_login(write_secret.reveal())

    cert_path: str | None = None
    cert_ref = _secret_ref(connection.id, "ssl_root_cert")
    if await secrets.exists(cert_ref):
        cert_secret = await _get_login_secret(secrets, cert_ref, kind="SSL root cert")
        cert_path = await _materialize_root_cert(connection.id, cert_secret.reveal())

    config = PostgresConnectionConfig(
        connection_id=connection.id,
        host=connection.host,
        port=connection.port,
        dbname=connection.database,
        ssl_mode=connection.ssl_mode,
        read_user=read_user,
        read_password=read_password,
        write_user=write_user,
        write_password=write_password,
        ssl_root_cert_path=cert_path,
    )
    return PostgresConnector(config)


# ---- practice copies (SPEC-012 R2/R6/R10) --------------------------------------------------
#
# `core/practice` and `core/engine` never import `core.connectors.postgres.*` directly (the
# `.importlinter` "psycopg only in core.connectors and core.common.db" contract forbids it, even
# transitively); this module is the one sanctioned bridge, exactly like `build_connector` above.


async def create_practice_copy(
    secrets: SecretsStore,
    settings: Settings,
    connection: Connection,
    *,
    sql_statements: list[str],
    confirmed_rules: list[Any],
    max_tables: int,
    max_rows_per_table: int,
    max_rows_total: int,
    large_table_policy: str,
    run_id: str,
) -> pg_practice_copy.PracticeCopy:
    connector = await build_read_only_connector(secrets, connection)
    snapshot = await connector.introspect()
    options = pg_practice_copy.PracticeOptions(
        max_rows_per_table=max_rows_per_table,
        max_rows_total=max_rows_total,
        large_table_policy=large_table_policy,  # type: ignore[arg-type]
    )
    return await pg_practice_copy.create_copy(
        source_connector=connector,
        snapshot=snapshot,
        sql_statements=sql_statements,
        confirmed_rules=confirmed_rules,
        max_tables=max_tables,
        options=options,
        run_id=run_id,
        admin_url=settings.practice_admin_url,
    )


async def destroy_practice_copy(settings: Settings, run_id: str) -> None:
    await pg_practice_copy.destroy_by_run_id(settings.practice_admin_url, run_id)


def practice_scratch_connector(settings: Settings, run_id: str) -> PostgresConnector:
    return pg_practice_copy.build_scratch_connector(settings.practice_admin_url, run_id)


async def list_practice_databases(settings: Settings) -> list[str]:
    return await pg_practice_copy.list_scratch_databases(settings.practice_admin_url)


@dataclass(frozen=True)
class ConnectionTestOutcome:
    status: str  # "ready" | "failed"
    checks: list[pg_checks.CheckResult]
    first_failure: str | None


async def test_connection(
    session: AsyncSession, secrets: SecretsStore, connection: Connection, *, actor: str
) -> ConnectionTestOutcome:
    """Runs R4's checks, updates `connection`'s status/last_tested_at/last_error, and writes an
    audit row. Never modifies the customer database."""
    connector = await build_connector(secrets, connection)
    all_checks: list[pg_checks.CheckResult] = []

    try:
        async with connector.connect("read") as conn:
            all_checks.extend(
                await pg_checks.run_read_login_checks(
                    conn,
                    role=connector.config.read_user,
                    dbname=connection.database,
                    ssl_mode=connection.ssl_mode,
                )
            )
    except Exception as exc:  # noqa: BLE001 - any connect/check failure fails the test, not the caller
        all_checks.append(pg_checks.CheckResult("read_login_connects", False, str(exc)))

    if connection.write_secret_ref:
        try:
            async with connector.connect("write") as conn:
                all_checks.extend(
                    await pg_checks.run_write_login_checks(
                        conn, role=connector.config.write_user or ""
                    )
                )
        except Exception as exc:  # noqa: BLE001
            all_checks.append(pg_checks.CheckResult("write_login_connects", False, str(exc)))

    failures = [c for c in all_checks if not c.ok]
    status = "failed" if failures else "ready"
    first_failure = failures[0].detail if failures else None

    connection.status = status
    connection.last_tested_at = datetime.now(UTC)
    connection.last_error = first_failure
    await record_audit(
        session,
        actor=actor,
        action="connection.test",
        subject_type="connection",
        subject_id=connection.id,
        details={"status": status, "checks": len(all_checks), "failures": len(failures)},
    )
    return ConnectionTestOutcome(status=status, checks=all_checks, first_failure=first_failure)


def compute_content_hash(snapshot: SchemaSnapshot) -> str:
    canonical = json.dumps(snapshot.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


async def create_schema_snapshot(
    session: AsyncSession, secrets: SecretsStore, connection: Connection
) -> SchemaSnapshotRow:
    """R8: introspects, hashes, and stores a new row only if the hash changed from the latest."""
    connector = await build_connector(secrets, connection)
    snapshot = await connector.introspect()
    content_hash = compute_content_hash(snapshot)

    latest = await get_latest_schema_snapshot(session, connection.id)
    if latest is not None and latest.content_hash == content_hash:
        return latest

    row = SchemaSnapshotRow(
        id=new_id("snap"),
        tenant_id=get_tenant_id(),
        connection_id=connection.id,
        snapshot=snapshot.model_dump(mode="json"),
        content_hash=content_hash,
    )
    session.add(row)
    await session.flush()
    return row


async def get_latest_schema_snapshot(
    session: AsyncSession, connection_id: str
) -> SchemaSnapshotRow | None:
    result = await session.execute(
        tenant_select(SchemaSnapshotRow)
        .where(SchemaSnapshotRow.connection_id == connection_id)
        .order_by(SchemaSnapshotRow.taken_at.desc())
        .limit(1)
    )
    return result.scalars().first()


def allowed_tables_from_row(row: SchemaSnapshotRow) -> frozenset[str]:
    snapshot = SchemaSnapshot.model_validate(row.snapshot)
    return snapshot.allowed_tables


@dataclass(frozen=True)
class QueryRequest:
    sql: str
    params: dict[str, Any]
    max_rows: int


MAX_QUERY_ENDPOINT_ROWS = 1_000


async def run_query(
    session: AsyncSession,
    secrets: SecretsStore,
    connection: Connection,
    request: QueryRequest,
    *,
    actor: str,
) -> ResultSet:
    """R9: the UI/testing query console path. Validates, runs, audits (SQL hash only, never the
    parameter values)."""
    snapshot_row = await get_latest_schema_snapshot(session, connection.id)
    allowed_tables = (
        allowed_tables_from_row(snapshot_row) if snapshot_row is not None else frozenset()
    )

    sql_hash = hashlib.sha256(request.sql.encode("utf-8")).hexdigest()
    settings = get_settings()
    try:
        validated = validate_sql(request.sql, allowed_tables=allowed_tables, params=request.params)
        connector = await build_connector(secrets, connection)
        limits = Limits(
            max_rows=min(request.max_rows, MAX_QUERY_ENDPOINT_ROWS),
            max_plan_cost=settings.db_max_plan_cost,
            max_plan_rows=settings.db_max_plan_rows,
            statement_timeout_ms=settings.db_statement_timeout_ms,
        )
        result = await connector.run_read(validated, limits)
    except SqlRejected as exc:
        await record_audit(
            session,
            actor=actor,
            action="connection.query",
            subject_type="connection",
            subject_id=connection.id,
            details={
                "sql_hash": sql_hash,
                "sql_length": len(request.sql),
                "outcome": "rejected",
                "code": exc.code,
            },
        )
        raise

    await record_audit(
        session,
        actor=actor,
        action="connection.query",
        subject_type="connection",
        subject_id=connection.id,
        details={
            "sql_hash": sql_hash,
            "sql_length": len(request.sql),
            "tables": sorted(validated.referenced_tables),
            "duration_ms": result.duration_ms,
            "rows": result.row_count,
            "truncated": result.truncated,
            "outcome": "ok",
        },
    )
    return result


@dataclass(frozen=True)
class GatewayQueryExecutor:
    """A `core.analyzer.queries.QueryExecutor` wired directly to this gateway, for callers that
    already hold a connection outside the engine (R10's rule-edit recompute: the API layer
    legitimately talks to `core.db_gateway` directly, same as `run_query` above; only engine
    *nodes* are required to go through `ctx.db` instead)."""

    session: AsyncSession
    secrets: SecretsStore
    settings: Settings
    connection: Connection
    allowed_tables: frozenset[str]

    async def run_select(
        self, sql: str, params: dict[str, object], *, max_rows: int, timeout_s: int
    ) -> ResultSet:
        validated = validate_sql(sql, allowed_tables=self.allowed_tables, params=params)
        connector = await build_connector(self.secrets, self.connection)
        limits = Limits(
            max_rows=max_rows,
            max_plan_cost=self.settings.db_max_plan_cost,
            max_plan_rows=self.settings.db_max_plan_rows,
            statement_timeout_ms=min(timeout_s * 1000, self.settings.db_statement_timeout_ms),
        )
        return await connector.run_read(validated, limits)
