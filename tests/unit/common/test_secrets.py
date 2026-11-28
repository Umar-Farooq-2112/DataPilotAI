import asyncio
import io
import json
import logging
import os
import sys
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from core.common.secrets import (
    InvalidSecretRef,
    LocalFileSecretsStore,
    Secret,
    SecretNotFound,
    SecretsDecryptError,
    validate_ref,
)
from core.observability.logging import JSONFormatter


def _key() -> str:
    return Fernet.generate_key().decode()


def test_validate_ref_accepts_valid_format() -> None:
    assert validate_ref("secret://llm/openai") == "secret://llm/openai"


@pytest.mark.parametrize(
    "bad", ["not-a-ref", "secret://", "secret://UPPER/x", "secret://a/B", "http://a/b"]
)
def test_validate_ref_rejects_invalid_format(bad: str) -> None:
    with pytest.raises(InvalidSecretRef):
        validate_ref(bad)


def test_secret_repr_and_str_are_masked() -> None:
    secret = Secret("the-real-value")
    assert repr(secret) == "***"
    assert str(secret) == "***"
    assert secret.reveal() == "the-real-value"


async def test_put_get_delete_exists_round_trip(tmp_path: Path) -> None:
    store = LocalFileSecretsStore(str(tmp_path / "secrets.json"), _key())
    ref = "secret://llm/openai"

    assert await store.exists(ref) is False
    await store.put(ref, "sk-abc123")
    assert await store.exists(ref) is True
    secret = await store.get(ref)
    assert secret.reveal() == "sk-abc123"

    await store.delete(ref)
    assert await store.exists(ref) is False
    with pytest.raises(SecretNotFound):
        await store.get(ref)


async def test_get_unknown_ref_raises_secret_not_found(tmp_path: Path) -> None:
    store = LocalFileSecretsStore(str(tmp_path / "secrets.json"), _key())
    with pytest.raises(SecretNotFound):
        await store.get("secret://llm/missing")


async def test_file_on_disk_does_not_contain_plaintext(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    store = LocalFileSecretsStore(str(path), _key())
    await store.put("secret://llm/openai", "sk-super-secret-value")
    on_disk = path.read_text(encoding="utf-8")
    assert "sk-super-secret-value" not in on_disk


async def test_wrong_master_key_raises_decrypt_error(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    store_a = LocalFileSecretsStore(str(path), _key())
    await store_a.put("secret://llm/openai", "sk-abc")

    store_b = LocalFileSecretsStore(str(path), _key())
    with pytest.raises(SecretsDecryptError) as exc_info:
        await store_b.get("secret://llm/openai")
    assert "sk-abc" not in str(exc_info.value)


async def test_50_concurrent_puts_leave_all_values(tmp_path: Path) -> None:
    store = LocalFileSecretsStore(str(tmp_path / "secrets.json"), _key())
    await asyncio.gather(*(store.put(f"secret://llm/key{i}", f"value-{i}") for i in range(50)))
    for i in range(50):
        secret = await store.get(f"secret://llm/key{i}")
        assert secret.reveal() == f"value-{i}"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file mode is not meaningful on Windows")
async def test_file_mode_is_0600_on_posix(tmp_path: Path) -> None:
    path = tmp_path / "secrets.json"
    store = LocalFileSecretsStore(str(path), _key())
    await store.put("secret://llm/openai", "sk-abc")
    mode = os.stat(path).st_mode & 0o777
    assert mode == 0o600


async def test_value_read_from_store_is_redacted_from_logs(tmp_path: Path) -> None:
    store = LocalFileSecretsStore(str(tmp_path / "secrets.json"), _key())
    await store.put("secret://llm/openai", "sk-logged-value-unique-xyz")
    await store.get("secret://llm/openai")  # registers it for redaction (R8)

    logger = logging.getLogger("datapilot.test.secrets")
    logger.setLevel(logging.INFO)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JSONFormatter())
    logger.addHandler(handler)
    try:
        logger.info("using key sk-logged-value-unique-xyz")
    finally:
        logger.removeHandler(handler)

    payload = json.loads(stream.getvalue().strip())
    assert "sk-logged-value-unique-xyz" not in payload["msg"]
    assert "***" in payload["msg"]
