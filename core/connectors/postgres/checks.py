"""Connection test checks (SPEC-005 R4): read-login and write-login safety checks, run with
plain `SELECT`s against `pg_catalog` (never by attempting a write).
"""

from dataclasses import dataclass
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from core.practice.ddl import quote_ident

CHECK_STATEMENT_TIMEOUT_MS = 5_000
MAX_OFFENDING_OBJECTS = 10

_DANGEROUS_ROLE_MEMBERSHIPS = (
    "pg_write_all_data",
    "pg_execute_server_program",
    "pg_read_server_files",
    "pg_write_server_files",
    "pg_signal_backend",
)


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str
    is_warning: bool = False


async def _set_check_timeout(conn: AsyncConnection) -> None:
    # `SET` doesn't accept bind parameters at all; `set_config` is the parameterized equivalent.
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT set_config('statement_timeout', %s, false)",
            (str(CHECK_STATEMENT_TIMEOUT_MS),),
        )


async def _role_flags(conn: AsyncConnection, role: str) -> dict[str, Any]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(
            """
            SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication
            FROM pg_roles WHERE rolname = %s
            """,
            (role,),
        )
        row = await cur.fetchone()
        return row or {}


async def _current_user(conn: AsyncConnection) -> str:
    async with conn.cursor() as cur:
        await cur.execute("SELECT current_user")
        row = await cur.fetchone()
        return str(row[0]) if row else ""


async def _server_version(conn: AsyncConnection) -> str:
    async with conn.cursor() as cur:
        await cur.execute("SHOW server_version")
        row = await cur.fetchone()
        return str(row[0]) if row else "unknown"


async def _is_ssl_in_use(conn: AsyncConnection) -> bool:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute("SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()")
        row = await cur.fetchone()
        return bool(row and row.get("ssl"))


async def _role_memberships(
    conn: AsyncConnection, role: str, candidates: tuple[str, ...]
) -> list[str]:
    async with conn.cursor() as cur:
        memberships = []
        for candidate in candidates:
            await cur.execute("SELECT pg_has_role(%s, %s, 'member')", (role, candidate))
            row = await cur.fetchone()
            if row and row[0]:
                memberships.append(candidate)
        return memberships


async def _tables_with_privilege(
    conn: AsyncConnection, role: str, privileges: tuple[str, ...], limit: int
) -> list[str]:
    """Tables in non-system schemas where `role` has ANY of `privileges` (OR across the list)."""
    async with conn.cursor() as cur:
        offenders: list[str] = []
        await cur.execute(
            """
            SELECT n.nspname, c.relname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind IN ('r', 'p')
              AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
            ORDER BY n.nspname, c.relname
            """
        )
        rows = await cur.fetchall()
        for nspname, relname in rows:
            qualified = f"{nspname}.{relname}"
            # `has_table_privilege`'s text-argument overload parses its input the same way a
            # `::regclass` cast does: unquoted parts get the normal SQL identifier-folding
            # (lowercased), which silently breaks for any schema/table that isn't already
            # lowercase (e.g. AdventureWorks's `"HumanResources"` schema) - found live via a real
            # connection test against it ("schema \"humanresources\" does not exist"). Quoting
            # each part explicitly makes the lookup case-exact regardless of naming convention.
            quoted = f"{quote_ident(nspname)}.{quote_ident(relname)}"
            for priv in privileges:
                await cur.execute("SELECT has_table_privilege(%s, %s, %s)", (role, quoted, priv))
                row = await cur.fetchone()
                if row and row[0]:
                    offenders.append(f"{qualified} ({priv})")
                    break
            if len(offenders) >= limit:
                break
        return offenders


async def _sequences_with_update(conn: AsyncConnection, role: str, limit: int) -> list[str]:
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT n.nspname, c.relname
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.relkind = 'S'
              AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
            ORDER BY n.nspname, c.relname
            """
        )
        rows = await cur.fetchall()
        offenders: list[str] = []
        for nspname, relname in rows:
            qualified = f"{nspname}.{relname}"
            quoted = f"{quote_ident(nspname)}.{quote_ident(relname)}"
            await cur.execute("SELECT has_sequence_privilege(%s, %s, 'UPDATE')", (role, quoted))
            row = await cur.fetchone()
            if row and row[0]:
                offenders.append(qualified)
            if len(offenders) >= limit:
                break
        return offenders


async def _schemas_with_create(conn: AsyncConnection, role: str, limit: int) -> list[str]:
    async with conn.cursor() as cur:
        await cur.execute(
            """
            SELECT nspname FROM pg_namespace
            WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
            ORDER BY nspname
            """
        )
        rows = await cur.fetchall()
        offenders: list[str] = []
        for (nspname,) in rows:
            await cur.execute("SELECT has_schema_privilege(%s, %s, 'CREATE')", (role, nspname))
            row = await cur.fetchone()
            if row and row[0]:
                offenders.append(nspname)
            if len(offenders) >= limit:
                break
        return offenders


async def _has_database_create(conn: AsyncConnection, role: str, dbname: str) -> bool:
    async with conn.cursor() as cur:
        await cur.execute("SELECT has_database_privilege(%s, %s, 'CREATE')", (role, dbname))
        row = await cur.fetchone()
        return bool(row and row[0])


async def run_read_login_checks(
    conn: AsyncConnection, *, role: str, dbname: str, ssl_mode: str
) -> list[CheckResult]:
    """R4's read-login checks. `conn` must already be connected as the read login."""
    results: list[CheckResult] = []
    await _set_check_timeout(conn)

    version = await _server_version(conn)
    results.append(CheckResult("server_version", True, version))

    ssl_in_use = await _is_ssl_in_use(conn) if ssl_mode != "disable" else False
    results.append(
        CheckResult(
            "tls", True, f"TLS {'in use' if ssl_in_use else 'not in use'} (sslmode={ssl_mode})"
        )
    )

    flags = await _role_flags(conn, role)
    if flags.get("rolsuper"):
        results.append(CheckResult("not_superuser", False, f"{role} is a superuser"))
    else:
        results.append(CheckResult("not_superuser", True, f"{role} is not a superuser"))

    for flag_key, check_name, label in (
        ("rolcreaterole", "no_createrole", "CREATEROLE"),
        ("rolcreatedb", "no_createdb", "CREATEDB"),
    ):
        if flags.get(flag_key):
            results.append(CheckResult(check_name, False, f"{role} has {label}"))
        else:
            results.append(CheckResult(check_name, True, f"{role} does not have {label}"))

    if flags.get("rolreplication"):
        results.append(CheckResult("no_replication", False, f"{role} has REPLICATION"))
    else:
        results.append(CheckResult("no_replication", True, f"{role} does not have REPLICATION"))

    dangerous_members = await _role_memberships(conn, role, _DANGEROUS_ROLE_MEMBERSHIPS)
    if dangerous_members:
        results.append(
            CheckResult(
                "no_dangerous_role_membership",
                False,
                f"{role} is a member of: {', '.join(dangerous_members)}",
            )
        )
    else:
        results.append(
            CheckResult("no_dangerous_role_membership", True, "no dangerous role memberships")
        )

    if flags.get("rolbypassrls"):
        results.append(CheckResult("bypassrls", True, f"{role} has BYPASSRLS", is_warning=True))

    write_tables = await _tables_with_privilege(
        conn, role, ("INSERT", "UPDATE", "DELETE", "TRUNCATE"), MAX_OFFENDING_OBJECTS
    )
    if write_tables:
        results.append(
            CheckResult(
                "no_table_write_privilege",
                False,
                f"{role} can write to: {', '.join(write_tables)}",
            )
        )
    else:
        results.append(
            CheckResult("no_table_write_privilege", True, "no write privilege on any table")
        )

    sequence_offenders = await _sequences_with_update(conn, role, MAX_OFFENDING_OBJECTS)
    if sequence_offenders:
        results.append(
            CheckResult(
                "no_sequence_update_privilege",
                False,
                f"{role} can UPDATE sequences: {', '.join(sequence_offenders)}",
            )
        )
    else:
        results.append(
            CheckResult("no_sequence_update_privilege", True, "no UPDATE privilege on any sequence")
        )

    schema_offenders = await _schemas_with_create(conn, role, MAX_OFFENDING_OBJECTS)
    if schema_offenders:
        results.append(
            CheckResult(
                "no_schema_create_privilege",
                False,
                f"{role} can CREATE in schemas: {', '.join(schema_offenders)}",
            )
        )
    else:
        results.append(
            CheckResult("no_schema_create_privilege", True, "no CREATE privilege on any schema")
        )

    if await _has_database_create(conn, role, dbname):
        results.append(
            CheckResult("no_database_create_privilege", False, f"{role} can CREATE on {dbname}")
        )
    else:
        results.append(
            CheckResult("no_database_create_privilege", True, f"{role} cannot CREATE on {dbname}")
        )

    return results


MIN_WRITE_SUPPORT_VERSION_NUM = 130_000  # SPEC-009 R3: pg_xact_status needs PostgreSQL >= 13


async def _server_version_num(conn: AsyncConnection) -> int:
    async with conn.cursor() as cur:
        await cur.execute("SHOW server_version_num")
        row = await cur.fetchone()
        return int(row[0]) if row else 0


async def run_write_login_checks(conn: AsyncConnection, *, role: str) -> list[CheckResult]:
    """R4's write-login checks. `conn` must already be connected as the write login."""
    results: list[CheckResult] = []
    await _set_check_timeout(conn)

    results.append(CheckResult("connects", True, f"{role} connects"))

    version_num = await _server_version_num(conn)
    if version_num >= MIN_WRITE_SUPPORT_VERSION_NUM:
        results.append(
            CheckResult("write_support_version", True, f"server_version_num {version_num}")
        )
    else:
        results.append(
            CheckResult(
                "write_support_version",
                False,
                f"server_version_num {version_num} is below the PostgreSQL 13 minimum "
                "required for exactly-once write reconciliation (SPEC-009)",
            )
        )

    try:
        async with conn.cursor() as cur:
            await cur.execute("SELECT pg_xact_status(pg_current_xact_id())")
        results.append(
            CheckResult("pg_xact_status_callable", True, f"{role} can call pg_xact_status")
        )
    except Exception as exc:  # noqa: BLE001 - any failure here fails this one check, not the test
        results.append(
            CheckResult(
                "pg_xact_status_callable", False, f"{role} cannot call pg_xact_status: {exc}"
            )
        )

    flags = await _role_flags(conn, role)
    if flags.get("rolsuper"):
        results.append(CheckResult("not_superuser", False, f"{role} is a superuser"))
    else:
        results.append(CheckResult("not_superuser", True, f"{role} is not a superuser"))

    writable = await _tables_with_privilege(conn, role, ("INSERT", "UPDATE"), 1)
    if writable:
        results.append(CheckResult("has_writable_tables", True, f"can write to {writable[0]}"))
    else:
        results.append(
            CheckResult("has_writable_tables", True, "no writable tables", is_warning=True)
        )

    deletes = await _tables_with_privilege(conn, role, ("DELETE",), MAX_OFFENDING_OBJECTS)
    truncates = await _tables_with_privilege(conn, role, ("TRUNCATE",), MAX_OFFENDING_OBJECTS)
    schema_offenders = await _schemas_with_create(conn, role, MAX_OFFENDING_OBJECTS)
    if deletes or truncates or schema_offenders:
        detail_parts = []
        if deletes:
            detail_parts.append(f"DELETE on: {', '.join(deletes)} (used by delete tools)")
        blocked = []
        if truncates:
            blocked.append(f"TRUNCATE on: {', '.join(truncates)}")
        if schema_offenders:
            blocked.append(f"CREATE on schemas: {', '.join(schema_offenders)}")
        if blocked:
            detail_parts.append(
                "; ".join(blocked) + " (allowed; the platform blocks these statements anyway)"
            )
        results.append(
            CheckResult("no_delete_truncate_create", True, "; ".join(detail_parts), is_warning=True)
        )
    else:
        results.append(CheckResult("no_delete_truncate_create", True, "no DELETE/TRUNCATE/CREATE"))

    return results
