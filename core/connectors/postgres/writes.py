"""Pure helpers for the write path (SPEC-009 R3/R6): diffing before/after row images and hashing
the affected primary-key set. No I/O, no psycopg — kept separate from `connector.py` so the
diffing logic is unit-testable without a database."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any

from core.connectors.base import RowDiff, ValidatedWriteSQL


def pk_value(row: dict[str, Any], pk_columns: Sequence[str]) -> dict[str, Any]:
    return {col: row[col] for col in pk_columns}


def diff_row(pk: dict[str, Any], before: dict[str, Any] | None, after: dict[str, Any]) -> RowDiff:
    if before is None:
        return RowDiff(pk=pk, before=None, after=after, changed_columns=())
    changed = tuple(sorted(col for col in after if col in before and before[col] != after[col]))
    return RowDiff(pk=pk, before=before, after=after, changed_columns=changed)


def compute_key_set_hash(pks: Sequence[dict[str, Any]]) -> str:
    """sha256 over the sorted set of affected primary keys (R3), independent of row order so an
    apply that touches exactly the same rows as its preview always matches, however Postgres
    chose to return them."""
    canonical = sorted(
        json.dumps(pk, sort_keys=True, default=str, separators=(",", ":")) for pk in pks
    )
    digest = hashlib.sha256("|".join(canonical).encode("utf-8"))
    return digest.hexdigest()


def write_fingerprint(sql: ValidatedWriteSQL, rows: Sequence[dict[str, Any]]) -> str:
    """The preview/apply conflict fingerprint. UPDATE/DELETE: the affected primary-key set. INSERT:
    the values of the columns the statement names (all columns when it names none), because a
    rolled-back preview still consumes sequence values, so generated keys never match at apply."""
    if sql.statement_kind != "insert":
        return compute_key_set_hash([pk_value(r, sql.pk_columns) for r in rows])
    return compute_key_set_hash([{c: r[c] for c in (sql.insert_columns or tuple(r))} for r in rows])


__all__ = ["pk_value", "diff_row", "compute_key_set_hash", "write_fingerprint"]
