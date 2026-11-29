"""JSON-safe value conversion for `ResultSet` rows (SPEC-005 R7).

Pure, no I/O: takes the Python values psycopg already decoded (`datetime`/`date`/`time`,
`Decimal`, `UUID`, `bytes`, `list`, `dict`) and converts them to values `json.dumps` can handle
without loss of the original meaning.
"""

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

MAX_TEXT_LENGTH = 10_000


def make_value_json_safe(value: Any) -> tuple[Any, bool]:
    """Returns `(json_safe_value, was_truncated)`. `was_truncated` is true only when a text
    value was cut at `MAX_TEXT_LENGTH` characters."""
    if value is None:
        return None, False
    if isinstance(value, bool):
        return value, False
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(), False
    if isinstance(value, Decimal):
        return str(value), False
    if isinstance(value, UUID):
        return str(value), False
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$bytes": len(value)}, False
    if isinstance(value, str):
        if len(value) > MAX_TEXT_LENGTH:
            return value[:MAX_TEXT_LENGTH], True
        return value, False
    if isinstance(value, list):
        converted = [make_value_json_safe(item)[0] for item in value]
        return converted, False
    if isinstance(value, dict):
        # jsonb/json: preserved as-is, but nested values still need the same treatment so a
        # Decimal, date or UUID tucked inside a jsonb column doesn't break json.dumps either.
        converted_dict = {key: make_value_json_safe(val)[0] for key, val in value.items()}
        return converted_dict, False
    return value, False


def make_row_json_safe(row: list[Any]) -> tuple[list[Any], list[bool]]:
    """Converts one row; returns the row plus a per-column "this value was truncated" flag."""
    values: list[Any] = []
    truncated: list[bool] = []
    for value in row:
        safe_value, was_truncated = make_value_json_safe(value)
        values.append(safe_value)
        truncated.append(was_truncated)
    return values, truncated
