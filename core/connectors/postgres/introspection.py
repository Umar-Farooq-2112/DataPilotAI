"""Schema introspection (SPEC-005 R8): trusted `pg_catalog`/`information_schema` queries run
with the read login, producing a `SchemaSnapshot`. Only objects the read login can `SELECT` are
included. Documented in `docs/architecture/db-gateway.md`.
"""

from typing import Any, Literal

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from core.connectors.base import (
    CheckConstraintSnapshot,
    ColumnSnapshot,
    EnumTypeSnapshot,
    ForeignKeySnapshot,
    IndexSnapshot,
    PrimaryKeySnapshot,
    SchemaSnapshot,
    TableKind,
    TableSnapshot,
    UniqueConstraintSnapshot,
)

_SYSTEM_SCHEMAS = ("pg_catalog", "information_schema", "pg_toast")

_RELKIND_TO_KIND: dict[str, TableKind] = {
    "r": "table",
    "p": "partitioned_table",
    "v": "view",
    "m": "materialized_view",
}

_SCHEMAS_SQL = """
    SELECT schema_name
    FROM information_schema.schemata
    WHERE NOT (schema_name = ANY(%(system_schemas)s))
      AND schema_name NOT LIKE 'pg\\_temp\\_%%'
      AND schema_name NOT LIKE 'pg\\_toast\\_temp\\_%%'
    ORDER BY schema_name
"""

_TABLES_SQL = """
    SELECT c.oid AS table_oid, n.nspname AS schema_name, c.relname AS name, c.relkind AS relkind,
           c.reltuples::bigint AS estimated_row_count,
           obj_description(c.oid, 'pg_class') AS comment
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm')
      AND NOT (n.nspname = ANY(%(system_schemas)s))
      AND n.nspname NOT LIKE 'pg\\_temp\\_%%'
      AND has_table_privilege(c.oid, 'SELECT')
    ORDER BY n.nspname, c.relname
"""

_COLUMNS_SQL = """
    SELECT a.attrelid AS table_oid, a.attnum AS attnum, a.attname AS name,
           format_type(a.atttypid, a.atttypmod) AS data_type,
           NOT a.attnotnull AS nullable,
           (a.atthasdef OR a.attidentity <> '') AS has_default,
           (a.attidentity <> '') AS is_identity,
           (a.attgenerated <> '') AS is_generated,
           col_description(a.attrelid, a.attnum) AS comment,
           (SELECT pg_get_expr(d.adbin, d.adrelid)
              FROM pg_attrdef d
             WHERE d.adrelid = a.attrelid AND d.adnum = a.attnum) AS default_expr
    FROM pg_attribute a
    WHERE a.attrelid = ANY(%(oids)s) AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attrelid, a.attnum
"""

_ON_DELETE: dict[str, Literal["no_action", "restrict", "cascade", "set_null", "set_default"]] = {
    "a": "no_action",
    "r": "restrict",
    "c": "cascade",
    "n": "set_null",
    "d": "set_default",
}

_CONSTRAINTS_SQL = """
    SELECT con.oid AS con_oid, con.conrelid AS table_oid, con.conname AS name,
           con.contype AS contype, con.conkey AS conkey,
           con.confrelid AS confrelid, con.confkey AS confkey, con.confdeltype AS confdeltype,
           pg_get_constraintdef(con.oid) AS definition
    FROM pg_constraint con
    WHERE con.conrelid = ANY(%(oids)s) AND con.contype IN ('p', 'u', 'f', 'c')
    ORDER BY con.conrelid, con.conname
"""

_INDEXES_SQL = """
    SELECT i.indrelid AS table_oid, ic.relname AS name, i.indisunique AS is_unique,
           i.indkey::int2[] AS indkey
    FROM pg_index i
    JOIN pg_class ic ON ic.oid = i.indexrelid
    WHERE i.indrelid = ANY(%(oids)s)
    ORDER BY i.indrelid, ic.relname
"""

_REFERENCED_TABLE_SQL = """
    SELECT c.oid AS table_oid, n.nspname AS schema_name, c.relname AS name
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.oid = ANY(%(oids)s)
"""

_ENUM_TYPES_SQL = """
    SELECT n.nspname AS schema_name, t.typname AS name, e.enumlabel AS label
    FROM pg_type t
    JOIN pg_namespace n ON n.oid = t.typnamespace
    JOIN pg_enum e ON e.enumtypid = t.oid
    WHERE NOT (n.nspname = ANY(%(system_schemas)s))
    ORDER BY n.nspname, t.typname, e.enumsortorder
"""


async def _fetch_all(
    conn: AsyncConnection, sql: str, params: dict[str, object]
) -> list[dict[str, Any]]:
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, params)
        return await cur.fetchall()


async def introspect(conn: AsyncConnection) -> SchemaSnapshot:
    """Builds a version-1 `SchemaSnapshot` from `conn` (expected: a read-only connection using
    the connection's read login)."""
    # A list, not a tuple: psycopg3 adapts a list to a Postgres array (needed for `= ANY(...)`)
    # but adapts a tuple as a SQL row expression instead.
    system_schemas = list(_SYSTEM_SCHEMAS)

    schema_rows = await _fetch_all(conn, _SCHEMAS_SQL, {"system_schemas": system_schemas})
    schemas = tuple(row["schema_name"] for row in schema_rows)

    table_rows = await _fetch_all(conn, _TABLES_SQL, {"system_schemas": system_schemas})
    oids = [row["table_oid"] for row in table_rows]

    columns_by_table: dict[int, list[dict[str, Any]]] = {}
    attnum_to_name: dict[int, dict[int, str]] = {}
    if oids:
        for row in await _fetch_all(conn, _COLUMNS_SQL, {"oids": oids}):
            columns_by_table.setdefault(row["table_oid"], []).append(row)
            attnum_to_name.setdefault(row["table_oid"], {})[row["attnum"]] = row["name"]

    constraints_by_table: dict[int, list[dict[str, Any]]] = {}
    referenced_oids: set[int] = set()
    if oids:
        for row in await _fetch_all(conn, _CONSTRAINTS_SQL, {"oids": oids}):
            constraints_by_table.setdefault(row["table_oid"], []).append(row)
            if row["confrelid"]:
                referenced_oids.add(row["confrelid"])

    referenced_table_info: dict[int, tuple[str, str]] = {}
    referenced_attnum_to_name: dict[int, dict[int, str]] = {}
    if referenced_oids:
        ref_oid_list = list(referenced_oids)
        for row in await _fetch_all(conn, _REFERENCED_TABLE_SQL, {"oids": ref_oid_list}):
            referenced_table_info[row["table_oid"]] = (row["schema_name"], row["name"])
        for row in await _fetch_all(conn, _COLUMNS_SQL, {"oids": ref_oid_list}):
            referenced_attnum_to_name.setdefault(row["table_oid"], {})[row["attnum"]] = row["name"]

    indexes_by_table: dict[int, list[dict[str, Any]]] = {}
    if oids:
        for row in await _fetch_all(conn, _INDEXES_SQL, {"oids": oids}):
            indexes_by_table.setdefault(row["table_oid"], []).append(row)

    tables: list[TableSnapshot] = []
    for table_row in table_rows:
        oid = table_row["table_oid"]
        attnames = attnum_to_name.get(oid, {})

        columns = tuple(
            ColumnSnapshot(
                name=col["name"],
                data_type=col["data_type"],
                nullable=col["nullable"],
                has_default=col["has_default"],
                is_identity=col["is_identity"],
                is_generated=col["is_generated"],
                comment=col["comment"],
                default_expr=col["default_expr"],
            )
            for col in columns_by_table.get(oid, [])
        )

        primary_key: PrimaryKeySnapshot | None = None
        unique_constraints: list[UniqueConstraintSnapshot] = []
        foreign_keys: list[ForeignKeySnapshot] = []
        check_constraints: list[CheckConstraintSnapshot] = []

        for con in constraints_by_table.get(oid, []):
            contype = con["contype"]
            conkey = con["conkey"] or []
            col_names = tuple(attnames[k] for k in conkey if k in attnames)
            if contype == "p":
                primary_key = PrimaryKeySnapshot(name=con["name"], columns=col_names)
            elif contype == "u":
                unique_constraints.append(
                    UniqueConstraintSnapshot(name=con["name"], columns=col_names)
                )
            elif contype == "c":
                check_constraints.append(
                    CheckConstraintSnapshot(name=con["name"], expression=con["definition"])
                )
            elif contype == "f":
                ref_oid = con["confrelid"]
                ref_schema, ref_name = referenced_table_info.get(ref_oid, ("", ""))
                ref_attnames = referenced_attnum_to_name.get(ref_oid, {})
                ref_confkey = con["confkey"] or []
                ref_columns = tuple(ref_attnames[k] for k in ref_confkey if k in ref_attnames)
                foreign_keys.append(
                    ForeignKeySnapshot(
                        name=con["name"],
                        columns=col_names,
                        referenced_schema=ref_schema,
                        referenced_table=ref_name,
                        referenced_columns=ref_columns,
                        on_delete=_ON_DELETE[con["confdeltype"]],
                    )
                )

        indexes = tuple(
            IndexSnapshot(
                name=idx["name"],
                columns=tuple(attnames[k] for k in idx["indkey"] if k != 0 and k in attnames),
                is_unique=idx["is_unique"],
            )
            for idx in indexes_by_table.get(oid, [])
        )

        tables.append(
            TableSnapshot(
                schema_name=table_row["schema_name"],
                name=table_row["name"],
                kind=_RELKIND_TO_KIND[table_row["relkind"]],
                columns=columns,
                primary_key=primary_key,
                foreign_keys=tuple(foreign_keys),
                unique_constraints=tuple(unique_constraints),
                indexes=indexes,
                check_constraints=tuple(check_constraints),
                estimated_row_count=table_row["estimated_row_count"],
                comment=table_row["comment"],
            )
        )

    enum_rows = await _fetch_all(conn, _ENUM_TYPES_SQL, {"system_schemas": system_schemas})
    enums_by_type: dict[tuple[str, str], list[str]] = {}
    for row in enum_rows:
        enums_by_type.setdefault((row["schema_name"], row["name"]), []).append(row["label"])
    enum_types = tuple(
        EnumTypeSnapshot(schema_name=schema, name=name, labels=tuple(labels))
        for (schema, name), labels in enums_by_type.items()
    )

    return SchemaSnapshot(schemas=schemas, tables=tuple(tables), enum_types=enum_types)
