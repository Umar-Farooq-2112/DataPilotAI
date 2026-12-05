"""`core.engine.storage.put_payload` self-heals a missing bucket (no real S3/MinIO needed).

Reproduces a real bug (found testing the knowledge-map analysis pipeline end to end against a
real database with enough tables to spill a step's payload past `STEP_INLINE_MAX_BYTES`): nothing
in the codebase ever provisions the configured `S3_BUCKET`, so the first payload large enough to
need object storage raised an uncaught `botocore.errorfactory.NoSuchBucket`, crashing the worker
three times and failing the whole run with an opaque `worker_crashed` error.
"""

from unittest.mock import AsyncMock

import pytest
from botocore.exceptions import ClientError

from core.engine import storage


class _FakeS3Client:
    def __init__(self, put_object: AsyncMock, create_bucket: AsyncMock) -> None:
        self.put_object = put_object
        self.create_bucket = create_bucket

    async def __aenter__(self) -> "_FakeS3Client":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None


def _no_such_bucket() -> ClientError:
    return ClientError({"Error": {"Code": "NoSuchBucket", "Message": "nope"}}, "PutObject")


def _patch_client(monkeypatch: pytest.MonkeyPatch, client: _FakeS3Client) -> None:
    class _FakeSession:
        def client(self, *args: object, **kwargs: object) -> _FakeS3Client:
            return client

    monkeypatch.setattr(storage, "_session", lambda: _FakeSession())


async def test_put_payload_succeeds_without_a_retry_when_the_bucket_already_exists(
    monkeypatch: pytest.MonkeyPatch, base_env: None
) -> None:
    put_object = AsyncMock(return_value=None)
    create_bucket = AsyncMock(return_value=None)
    _patch_client(monkeypatch, _FakeS3Client(put_object, create_bucket))

    await storage.put_payload("k", {"a": 1})

    put_object.assert_awaited_once()
    create_bucket.assert_not_awaited()


async def test_put_payload_creates_the_bucket_and_retries_once_on_no_such_bucket(
    monkeypatch: pytest.MonkeyPatch, base_env: None
) -> None:
    put_object = AsyncMock(side_effect=[_no_such_bucket(), None])
    create_bucket = AsyncMock(return_value=None)
    _patch_client(monkeypatch, _FakeS3Client(put_object, create_bucket))

    await storage.put_payload("k", {"a": 1})

    assert put_object.await_count == 2
    create_bucket.assert_awaited_once()


async def test_put_payload_reraises_any_other_client_error(
    monkeypatch: pytest.MonkeyPatch, base_env: None
) -> None:
    def other_error() -> ClientError:
        return ClientError({"Error": {"Code": "AccessDenied", "Message": "nope"}}, "PutObject")

    put_object = AsyncMock(side_effect=[other_error()])
    create_bucket = AsyncMock(return_value=None)
    _patch_client(monkeypatch, _FakeS3Client(put_object, create_bucket))

    with pytest.raises(ClientError):
        await storage.put_payload("k", {"a": 1})

    create_bucket.assert_not_awaited()
