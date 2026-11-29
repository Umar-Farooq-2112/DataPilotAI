"""JSON-safe value conversion (SPEC-005 R7, acceptance #11)."""

import json
from datetime import date, datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from core.connectors.postgres.serialize import (
    MAX_TEXT_LENGTH,
    make_row_json_safe,
    make_value_json_safe,
)


def test_timestamp_becomes_iso_string() -> None:
    value = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    safe, truncated = make_value_json_safe(value)
    assert safe == value.isoformat()
    assert truncated is False
    json.dumps(safe)


def test_date_and_time_become_iso_strings() -> None:
    assert make_value_json_safe(date(2026, 1, 2))[0] == "2026-01-02"
    assert make_value_json_safe(time(3, 4, 5))[0] == "03:04:05"


def test_decimal_becomes_string() -> None:
    safe, _ = make_value_json_safe(Decimal("12.3456"))
    assert safe == "12.3456"
    assert isinstance(safe, str)


def test_uuid_becomes_string() -> None:
    value = UUID("12345678-1234-5678-1234-567812345678")
    safe, _ = make_value_json_safe(value)
    assert safe == str(value)


def test_bytea_becomes_length_marker_without_content() -> None:
    safe, _ = make_value_json_safe(b"secret-bytes")
    assert safe == {"$bytes": len(b"secret-bytes")}
    assert "secret" not in json.dumps(safe)


def test_long_text_is_truncated_with_marker() -> None:
    long_text = "x" * (MAX_TEXT_LENGTH + 500)
    safe, truncated = make_value_json_safe(long_text)
    assert len(safe) == MAX_TEXT_LENGTH
    assert truncated is True


def test_short_text_is_not_truncated() -> None:
    safe, truncated = make_value_json_safe("short")
    assert safe == "short"
    assert truncated is False


def test_arrays_and_jsonb_are_preserved() -> None:
    assert make_value_json_safe([1, 2, 3])[0] == [1, 2, 3]
    assert make_value_json_safe({"a": 1, "b": "two"})[0] == {"a": 1, "b": "two"}


def test_jsonb_with_nested_special_types_is_made_safe() -> None:
    value = {"id": UUID("12345678-1234-5678-1234-567812345678"), "amount": Decimal("1.50")}
    safe, _ = make_value_json_safe(value)
    assert safe == {"id": "12345678-1234-5678-1234-567812345678", "amount": "1.50"}
    json.dumps(safe)


def test_none_and_bool_pass_through() -> None:
    assert make_value_json_safe(None) == (None, False)
    assert make_value_json_safe(True) == (True, False)
    assert make_value_json_safe(False) == (False, False)


def test_make_row_json_safe_reports_per_column_truncation() -> None:
    row = ["short", "x" * (MAX_TEXT_LENGTH + 1), 42]
    values, truncated = make_row_json_safe(row)
    assert truncated == [False, True, False]
    assert values[0] == "short"
    assert len(values[1]) == MAX_TEXT_LENGTH
    assert values[2] == 42
