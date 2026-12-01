"""Practice data copy (SPEC-012 R5): the only place in the codebase issuing a raw `COPY` statement.
Streams `COPY (SELECT ...) TO STDOUT` on the source (read-login) connection directly into
`COPY ... FROM STDIN` on the destination (scratch-server) connection, binary-safe and with bounded
memory (one block at a time, never materializing the whole table).
"""

from __future__ import annotations

import psycopg


async def copy_table(
    *,
    source_conn: psycopg.AsyncConnection,
    dest_conn: psycopg.AsyncConnection,
    select_sql: str,
    dest_table: str,
    columns: tuple[str, ...],
) -> int:
    """`select_sql` is a complete `SELECT ... FROM ... ORDER BY ... LIMIT ...` statement (already
    built and limited by `core/practice/target.py`); `dest_table` is an already-quoted
    `"schema"."table"` identifier. Returns the number of rows written."""
    col_list = ", ".join(f'"{c}"' for c in columns)
    copy_out_sql = f"COPY ({select_sql}) TO STDOUT"
    copy_in_sql = f"COPY {dest_table} ({col_list}) FROM STDIN"

    async with source_conn.cursor() as out_cur, dest_conn.cursor() as in_cur:
        async with out_cur.copy(copy_out_sql) as out_copy:
            async with in_cur.copy(copy_in_sql) as in_copy:
                async for block in out_copy:
                    await in_copy.write(block)
        rowcount = in_cur.rowcount
        return rowcount if rowcount is not None and rowcount >= 0 else 0


__all__ = ["copy_table"]
