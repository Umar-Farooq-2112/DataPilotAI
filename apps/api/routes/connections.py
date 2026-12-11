"""Connections API (SPEC-005 R2, R4, R8, R9): create/list/get/delete, the connection test,
schema snapshots and the read-only query console endpoint.
"""

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from apps.api.deps import DEFAULT_ACTOR, require_admin, tenant_db_session
from apps.api.errors import ApiError
from core.analyzer.models import SchemaSnapshot as SchemaSnapshotRow
from core.analyzer.trigger import maybe_auto_analyze
from core.common.secrets import get_secrets_store
from core.connectors.base import PoolTimeout, QueryTimeout, QueryTooExpensive, ResultSet
from core.connectors.models import Connection
from core.connectors.postgres.network import HostNotAllowed
from core.db_gateway import gateway
from core.db_gateway.gateway import (
    ConnectionCredentialsUnavailable,
    ConnectionHasAgents,
    ConnectionNotFound,
    NewConnectionInput,
    QueryRequest,
)
from core.db_gateway.validator import SqlRejected

router = APIRouter(
    prefix="/v1/connections", tags=["connections"], dependencies=[Depends(require_admin)]
)

SslMode = Literal["disable", "require", "verify-full"]


# ---- Schemas --------------------------------------------------------------------------------


class ConnectionCreateRequest(BaseModel):
    project_id: str
    name: str
    host: str
    port: int = Field(ge=1, le=65535)
    database: str
    ssl_mode: SslMode
    read_user: str
    read_password: str
    write_user: str | None = None
    write_password: str | None = None
    ssl_root_cert: str | None = None


class ConnectionUpdateRequest(BaseModel):
    """PATCH semantics: every field is optional, and only the ones given are changed - so a
    renewed password can be sent on its own without resending the host, port or anything else."""

    name: str | None = None
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = None
    ssl_mode: SslMode | None = None
    read_user: str | None = None
    read_password: str | None = None
    write_user: str | None = None
    write_password: str | None = None
    ssl_root_cert: str | None = None
    remove_write_login: bool = False


class ConnectionOut(BaseModel):
    id: str
    project_id: str
    name: str
    engine: str
    host: str
    port: int
    database: str
    ssl_mode: str
    status: str
    last_tested_at: datetime | None
    last_error: str | None
    has_write_login: bool

    @classmethod
    def from_model(cls, connection: Connection) -> "ConnectionOut":
        return cls(
            id=connection.id,
            project_id=connection.project_id,
            name=connection.name,
            engine=connection.engine,
            host=connection.host,
            port=connection.port,
            database=connection.database,
            ssl_mode=connection.ssl_mode,
            status=connection.status,
            last_tested_at=connection.last_tested_at,
            last_error=connection.last_error,
            has_write_login=connection.write_secret_ref is not None,
        )


class CheckResultOut(BaseModel):
    name: str
    ok: bool
    detail: str
    is_warning: bool = False


class ConnectionTestResponse(BaseModel):
    status: str
    checks: list[CheckResultOut]


class SchemaSnapshotOut(BaseModel):
    id: str
    connection_id: str
    content_hash: str
    taken_at: datetime
    snapshot: dict[str, Any]

    @classmethod
    def from_model(cls, row: SchemaSnapshotRow) -> "SchemaSnapshotOut":
        return cls(
            id=row.id,
            connection_id=row.connection_id,
            content_hash=row.content_hash,
            taken_at=row.taken_at,
            snapshot=row.snapshot,
        )


class QueryRequestBody(BaseModel):
    sql: str
    params: dict[str, Any] = Field(default_factory=dict)
    max_rows: int = Field(default=500, ge=1, le=1000)


class ColumnMetaOut(BaseModel):
    name: str
    type: str
    truncated: bool = False


class QueryResponse(BaseModel):
    columns: list[ColumnMetaOut]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    duration_ms: float
    plan_cost: float | None = None

    @classmethod
    def from_result(cls, result: ResultSet) -> "QueryResponse":
        return cls(
            columns=[
                ColumnMetaOut(name=c.name, type=c.type, truncated=c.truncated)
                for c in result.columns
            ],
            rows=result.rows,
            row_count=result.row_count,
            truncated=result.truncated,
            duration_ms=result.duration_ms,
            plan_cost=result.plan_cost,
        )


SessionDep = Annotated[AsyncSession, Depends(tenant_db_session)]


async def _get_connection_or_404(session: AsyncSession, connection_id: str) -> Connection:
    try:
        return await gateway.get_connection(session, connection_id)
    except ConnectionNotFound as exc:
        raise ApiError(404, "not_found", f"connection {connection_id!r} not found") from exc


# ---- Routes ---------------------------------------------------------------------------------


@router.post("", response_model=ConnectionOut, status_code=201)
async def create_connection_route(
    body: ConnectionCreateRequest, session: SessionDep
) -> ConnectionOut:
    secrets = get_secrets_store()
    data = NewConnectionInput(
        project_id=body.project_id,
        name=body.name,
        host=body.host,
        port=body.port,
        database=body.database,
        ssl_mode=body.ssl_mode,
        read_user=body.read_user,
        read_password=body.read_password,
        write_user=body.write_user,
        write_password=body.write_password,
        ssl_root_cert=body.ssl_root_cert,
    )
    connection = await gateway.create_connection(session, secrets, data, actor=DEFAULT_ACTOR)
    return ConnectionOut.from_model(connection)


@router.get("", response_model=list[ConnectionOut])
async def list_connections_route(session: SessionDep) -> list[ConnectionOut]:
    rows = await gateway.list_connections(session)
    return [ConnectionOut.from_model(row) for row in rows]


@router.get("/{connection_id}", response_model=ConnectionOut)
async def get_connection_route(connection_id: str, session: SessionDep) -> ConnectionOut:
    connection = await _get_connection_or_404(session, connection_id)
    return ConnectionOut.from_model(connection)


@router.patch("/{connection_id}", response_model=ConnectionOut)
async def update_connection_route(
    connection_id: str, body: ConnectionUpdateRequest, session: SessionDep
) -> ConnectionOut:
    secrets = get_secrets_store()
    await _get_connection_or_404(session, connection_id)
    data = gateway.UpdateConnectionInput(
        name=body.name,
        host=body.host,
        port=body.port,
        database=body.database,
        ssl_mode=body.ssl_mode,
        read_user=body.read_user,
        read_password=body.read_password,
        write_user=body.write_user,
        write_password=body.write_password,
        ssl_root_cert=body.ssl_root_cert,
        remove_write_login=body.remove_write_login,
    )
    connection = await gateway.update_connection(
        session, secrets, connection_id, data, actor=DEFAULT_ACTOR
    )
    return ConnectionOut.from_model(connection)


@router.delete("/{connection_id}", status_code=204)
async def delete_connection_route(connection_id: str, session: SessionDep) -> None:
    secrets = get_secrets_store()
    await _get_connection_or_404(session, connection_id)
    try:
        await gateway.delete_connection(session, secrets, connection_id, actor=DEFAULT_ACTOR)
    except ConnectionHasAgents as exc:
        raise ApiError(
            409, "conflict", "connection is still referenced by one or more agents"
        ) from exc


@router.post("/{connection_id}/test", response_model=ConnectionTestResponse)
async def test_connection_route(connection_id: str, session: SessionDep) -> ConnectionTestResponse:
    secrets = get_secrets_store()
    connection = await _get_connection_or_404(session, connection_id)
    try:
        outcome = await gateway.test_connection(session, secrets, connection, actor=DEFAULT_ACTOR)
    except HostNotAllowed as exc:
        raise ApiError(422, "host_not_allowed", str(exc)) from exc
    except ConnectionCredentialsUnavailable as exc:
        raise ApiError(409, "credentials_unavailable", str(exc)) from exc
    await maybe_auto_analyze(session, connection_id, outcome.status)
    return ConnectionTestResponse(
        status=outcome.status,
        checks=[
            CheckResultOut(name=c.name, ok=c.ok, detail=c.detail, is_warning=c.is_warning)
            for c in outcome.checks
        ],
    )


@router.post("/{connection_id}/schema-snapshots", response_model=SchemaSnapshotOut, status_code=201)
async def create_schema_snapshot_route(
    connection_id: str, session: SessionDep
) -> SchemaSnapshotOut:
    secrets = get_secrets_store()
    connection = await _get_connection_or_404(session, connection_id)
    try:
        row = await gateway.create_schema_snapshot(session, secrets, connection)
    except HostNotAllowed as exc:
        raise ApiError(422, "host_not_allowed", str(exc)) from exc
    except ConnectionCredentialsUnavailable as exc:
        raise ApiError(409, "credentials_unavailable", str(exc)) from exc
    return SchemaSnapshotOut.from_model(row)


@router.get("/{connection_id}/schema-snapshots/latest", response_model=SchemaSnapshotOut)
async def latest_schema_snapshot_route(
    connection_id: str, session: SessionDep
) -> SchemaSnapshotOut:
    await _get_connection_or_404(session, connection_id)
    row = await gateway.get_latest_schema_snapshot(session, connection_id)
    if row is None:
        raise ApiError(404, "not_found", "no schema snapshot has been taken yet")
    return SchemaSnapshotOut.from_model(row)


@router.post("/{connection_id}/query", response_model=QueryResponse)
async def query_route(
    connection_id: str, body: QueryRequestBody, session: SessionDep
) -> QueryResponse:
    connection = await _get_connection_or_404(session, connection_id)
    secrets = get_secrets_store()
    request = QueryRequest(sql=body.sql, params=body.params, max_rows=body.max_rows)
    try:
        result = await gateway.run_query(session, secrets, connection, request, actor=DEFAULT_ACTOR)
    except SqlRejected as exc:
        raise ApiError(422, exc.code, exc.message) from exc
    except HostNotAllowed as exc:
        raise ApiError(422, "host_not_allowed", str(exc)) from exc
    except QueryTooExpensive as exc:
        raise ApiError(422, "query_too_expensive", str(exc)) from exc
    except QueryTimeout as exc:
        raise ApiError(422, "query_timeout", str(exc)) from exc
    except PoolTimeout as exc:
        raise ApiError(503, "upstream_unavailable", str(exc)) from exc
    except ConnectionCredentialsUnavailable as exc:
        raise ApiError(409, "credentials_unavailable", str(exc)) from exc
    return QueryResponse.from_result(result)
