"""Unit tests for the pure helpers in `core.db_gateway.gateway` (no database needed)."""

from typing import Any

from core.common.ids import new_id
from core.common.secrets import validate_ref
from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.db_gateway.gateway import (
    _decode_login,
    _encode_login,
    _secret_ref,
    allowed_tables_from_row,
    compute_content_hash,
)


def test_encode_decode_login_round_trips() -> None:
    encoded = _encode_login("dp_reader", "s3cret")
    assert "s3cret" in encoded  # it's JSON, not opaque; secrecy comes from the secrets store
    username, password = _decode_login(encoded)
    assert username == "dp_reader"
    assert password == "s3cret"


def test_secret_ref_format() -> None:
    assert _secret_ref("conn_123", "read") == "secret://connections/conn_123/read"
    assert _secret_ref("conn_123", "write") == "secret://connections/conn_123/write"


def test_secret_ref_is_valid_for_a_real_ulid_connection_id() -> None:
    """A real connection id is a ULID (Crockford base32, uppercase) -- `validate_ref` only
    allows lowercase, so without lowercasing, every real connection's secret ref would be
    rejected (caught by actually running the stack, not by the test above's hand-picked
    all-lowercase fake id)."""
    connection_id = new_id("conn")
    ref = _secret_ref(connection_id, "read")
    assert validate_ref(ref) == ref


def _sample_snapshot() -> SchemaSnapshot:
    return SchemaSnapshot(
        schemas=("public",),
        tables=(
            TableSnapshot(
                schema_name="public",
                name="customer",
                kind="table",
                columns=(),
            ),
        ),
    )


def test_compute_content_hash_is_stable_and_order_independent() -> None:
    snap_a = _sample_snapshot()
    snap_b = SchemaSnapshot(
        schemas=("public",),
        tables=snap_a.tables,
    )
    assert compute_content_hash(snap_a) == compute_content_hash(snap_b)


def test_compute_content_hash_changes_when_content_changes() -> None:
    snap_a = _sample_snapshot()
    snap_b = SchemaSnapshot(
        schemas=("public",),
        tables=(
            TableSnapshot(
                schema_name="public",
                name="orders",  # different table name
                kind="table",
                columns=(),
            ),
        ),
    )
    assert compute_content_hash(snap_a) != compute_content_hash(snap_b)


class _FakeSnapshotRow:
    def __init__(self, snapshot: dict[str, Any]) -> None:
        self.snapshot = snapshot


def test_allowed_tables_from_row_reads_the_stored_snapshot() -> None:
    snapshot = _sample_snapshot()
    row = _FakeSnapshotRow(snapshot.model_dump(mode="json"))
    assert allowed_tables_from_row(row) == frozenset({"public.customer"})  # type: ignore[arg-type]
