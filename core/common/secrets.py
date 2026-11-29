"""The secrets store: `SecretsStore` protocol + `LocalFileSecretsStore` (R8).

References look like `secret://<namespace>/<name>`. Values are Fernet-encrypted at rest in one
JSON file and wrapped in `Secret` so they never print in logs or error messages by accident.
"""

import asyncio
import json
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken

from core.common.settings import get_settings
from core.observability.logging import register_secret_value

_REF_RE = re.compile(r"^secret://[a-z0-9_-]+/[a-z0-9_/-]+$")


class InvalidSecretRef(ValueError):
    """Raised when a reference doesn't match `secret://<namespace>/<name>`."""


def validate_ref(ref: str) -> str:
    if not _REF_RE.match(ref):
        raise InvalidSecretRef(f"invalid secret reference: {ref!r}")
    return ref


class SecretNotFound(KeyError):
    """Raised by get() when the reference has no stored value."""


class SecretsDecryptError(RuntimeError):
    """Raised when the configured master key cannot decrypt a stored value."""


class Secret:
    """Wraps a secret value so repr()/str() never print it; use .reveal() for the raw value."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "***"

    def __str__(self) -> str:
        return "***"


class SecretsStore(Protocol):
    async def put(self, ref: str, value: str) -> None: ...
    async def get(self, ref: str) -> Secret: ...
    async def delete(self, ref: str) -> None: ...
    async def exists(self, ref: str) -> bool: ...


class LocalFileSecretsStore:
    """One JSON file of Fernet-encrypted values at `file_path` (R8).

    Writes are atomic (temp file in the same directory, then `os.replace`) and serialized by an
    in-process `asyncio.Lock`; the file is created with mode 0600 on POSIX.
    """

    def __init__(self, file_path: str, master_key: str) -> None:
        self._path = Path(file_path)
        self._fernet = Fernet(master_key.encode())
        self._lock = asyncio.Lock()

    async def put(self, ref: str, value: str) -> None:
        validate_ref(ref)
        token = self._fernet.encrypt(value.encode()).decode()
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            data[ref] = token
            await asyncio.to_thread(self._write_all, data)

    async def get(self, ref: str) -> Secret:
        validate_ref(ref)
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
        if ref not in data:
            raise SecretNotFound(ref)
        try:
            plaintext = self._fernet.decrypt(data[ref].encode()).decode()
        except InvalidToken as exc:
            raise SecretsDecryptError(
                "could not decrypt the stored secret: the master key does not match"
            ) from exc
        register_secret_value(plaintext)
        return Secret(plaintext)

    async def delete(self, ref: str) -> None:
        validate_ref(ref)
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
            data.pop(ref, None)
            await asyncio.to_thread(self._write_all, data)

    async def exists(self, ref: str) -> bool:
        validate_ref(ref)
        async with self._lock:
            data = await asyncio.to_thread(self._read_all)
        return ref in data

    def _read_all(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        text = self._path.read_text(encoding="utf-8")
        if not text:
            return {}
        data: dict[str, str] = json.loads(text)
        return data

    def _write_all(self, data: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        if os.name == "posix":
            os.chmod(self._path, 0o600)


@lru_cache
def get_secrets_store() -> SecretsStore:
    """The process-wide `SecretsStore` (SPEC-005): built from settings, same pattern as
    `core.common.db.get_engine`. `SECRETS_BACKEND=local_file` is the only backend in v1."""
    settings = get_settings()
    if settings.secrets_backend == "local_file":
        return LocalFileSecretsStore(
            settings.secrets_file, settings.secrets_master_key.get_secret_value()
        )
    raise ValueError(f"unknown secrets backend: {settings.secrets_backend!r}")
