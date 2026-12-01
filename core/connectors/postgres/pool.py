"""Connection pooling and session safety (SPEC-005 R5): one `psycopg_pool.AsyncConnectionPool`
per connection id and login ("read" or "write"), created lazily, closed on shutdown.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import psycopg
from psycopg import AsyncConnection
from psycopg.conninfo import make_conninfo
from psycopg_pool import AsyncConnectionPool
from psycopg_pool import PoolTimeout as _LibPoolTimeout

from core.common.settings import get_settings
from core.connectors.base import PoolTimeout

APPLICATION_NAME = "datapilot"
IDLE_CLOSE_SECONDS = 300.0
POOL_WAIT_TIMEOUT_SECONDS = 10.0
IDLE_IN_TRANSACTION_TIMEOUT_MS = 30_000


@dataclass(frozen=True)
class ConnectParams:
    """Everything needed to open one login's connection to one customer database. `host` is
    kept for TLS verification; `hostaddr` is the pre-validated IP actually dialed (R3)."""

    host: str
    hostaddr: str
    port: int
    dbname: str
    user: str
    password: str
    sslmode: str
    sslrootcert: str | None = None  # a filesystem path, not inline PEM text
    read_only: bool = True


def build_conninfo(params: ConnectParams) -> str:
    kwargs: dict[str, str | int] = {
        "host": params.host,
        "hostaddr": params.hostaddr,
        "port": params.port,
        "dbname": params.dbname,
        "user": params.user,
        "password": params.password,
        "sslmode": params.sslmode,
        "application_name": APPLICATION_NAME,
    }
    if params.sslrootcert:
        kwargs["sslrootcert"] = params.sslrootcert
    return make_conninfo("", **kwargs)


def _pool_key(connection_id: str, login: str) -> str:
    return f"{connection_id}:{login}"


class PoolRegistry:
    """Process-wide registry of pools, one per `(connection_id, login)` (R5). A single instance
    is shared via `get_registry()`; tests construct their own to avoid cross-test leakage."""

    def __init__(self) -> None:
        self._pools: dict[str, AsyncConnectionPool] = {}
        self._params: dict[str, ConnectParams] = {}
        self._lock = asyncio.Lock()

    async def get_pool(
        self, connection_id: str, login: str, params: ConnectParams
    ) -> AsyncConnectionPool:
        key = _pool_key(connection_id, login)
        async with self._lock:
            existing = self._pools.get(key)
            if existing is not None and self._params.get(key) == params:
                return existing
            if existing is not None:
                await existing.close()  # params changed (e.g. password rotated): rebuild

            settings = get_settings()
            read_only = params.read_only

            async def _configure(conn: AsyncConnection) -> None:
                # Postgres's `SET` doesn't accept bind parameters at all (it's parsed, not
                # planned); `set_config` is the parameterized equivalent and takes text, so the
                # int settings are passed as their string form.
                async with conn.cursor() as cur:
                    await cur.execute(
                        "SELECT set_config('default_transaction_read_only', %s, false)",
                        ("on" if read_only else "off",),
                    )
                    await cur.execute(
                        "SELECT set_config('statement_timeout', %s, false)",
                        (str(settings.db_statement_timeout_ms),),
                    )
                    await cur.execute(
                        "SELECT set_config('idle_in_transaction_session_timeout', %s, false)",
                        (str(IDLE_IN_TRANSACTION_TIMEOUT_MS),),
                    )
                # The pool requires a connection it hands out to be idle, not mid-transaction;
                # these `SELECT`s opened one (psycopg's default is not autocommit).
                await conn.commit()

            pool = AsyncConnectionPool(
                conninfo=build_conninfo(params),
                min_size=0,
                max_size=settings.db_pool_max,
                max_idle=IDLE_CLOSE_SECONDS,
                timeout=POOL_WAIT_TIMEOUT_SECONDS,
                configure=_configure,
                open=False,
            )
            await pool.open(wait=False)
            self._pools[key] = pool
            self._params[key] = params
            return pool

    @asynccontextmanager
    async def connection(
        self, connection_id: str, login: str, params: ConnectParams
    ) -> AsyncIterator[AsyncConnection]:
        pool = await self.get_pool(connection_id, login, params)
        try:
            async with pool.connection(timeout=POOL_WAIT_TIMEOUT_SECONDS) as conn:
                yield conn
        except _LibPoolTimeout as exc:
            raise PoolTimeout(
                f"no pooled connection became available within {POOL_WAIT_TIMEOUT_SECONDS}s"
            ) from exc

    async def close_all(self) -> None:
        async with self._lock:
            for pool in self._pools.values():
                await pool.close()
            self._pools.clear()
            self._params.clear()


_registry = PoolRegistry()


def get_registry() -> PoolRegistry:
    return _registry


__all__ = [
    "APPLICATION_NAME",
    "ConnectParams",
    "PoolRegistry",
    "PoolTimeout",
    "build_conninfo",
    "get_registry",
]

# Re-exported for callers that only need to catch connection errors without importing psycopg
# themselves (still fine here: this module is inside core/connectors, the one allowed place).
OperationalError = psycopg.OperationalError
