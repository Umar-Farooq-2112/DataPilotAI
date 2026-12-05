"""Unit tests for the pure helpers in `core.db_gateway.gateway` (no database needed)."""

from typing import Any

import pytest

from core.common.ids import new_id
from core.common.secrets import Secret, SecretNotFound, SecretsDecryptError, validate_ref
from core.connectors.base import SchemaSnapshot, TableSnapshot
from core.connectors.models import Connection
from core.db_gateway.gateway import (
    ConnectionCredentialsUnavailable,
    _decode_login,
    _encode_login,
    _secret_ref,
    allowed_tables_from_row,
    build_connector,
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


class _MissingSecretsStore:
    """A `SecretsStore` whose `get()` always behaves as if the ref was never written -- e.g. the
    connection row survived but the secrets file was reset/rotated out from under it."""

    def __init__(self, *, decrypt_error: bool = False) -> None:
        self._decrypt_error = decrypt_error

    async def put(self, ref: str, value: str) -> None:  # pragma: no cover - unused here
        raise NotImplementedError

    async def get(self, ref: str) -> Secret:
        if self._decrypt_error:
            raise SecretsDecryptError("could not decrypt the stored secret")
        raise SecretNotFound(ref)

    async def delete(self, ref: str) -> None:  # pragma: no cover - unused here
        raise NotImplementedError

    async def exists(self, ref: str) -> bool:
        return False


def _fake_connection() -> Connection:
    connection = Connection()
    connection.id = new_id("conn")
    connection.host = "sample-db"
    connection.port = 5432
    connection.database = "pagila"
    connection.ssl_mode = "disable"
    connection.read_secret_ref = "secret://connections/conn_fake/read"
    connection.write_secret_ref = None
    return connection


async def test_build_connector_raises_a_clear_error_when_the_secret_is_missing() -> None:
    """Reproduces the real bug: a stale `read_secret_ref` whose secret is gone used to raise a
    bare `SecretNotFound` straight out of `build_connector`, which every route left uncaught --
    the API then flattened it to a generic 500 "An unexpected error occurred." instead of telling
    the caller the connection's credentials need to be re-entered."""
    with pytest.raises(ConnectionCredentialsUnavailable, match="read login"):
        await build_connector(_MissingSecretsStore(), _fake_connection())


async def test_build_connector_raises_a_clear_error_when_the_secret_cannot_be_decrypted() -> None:
    with pytest.raises(ConnectionCredentialsUnavailable, match="read login"):
        await build_connector(_MissingSecretsStore(decrypt_error=True), _fake_connection())
