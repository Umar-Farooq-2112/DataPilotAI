"""Shared fixtures: a default environment so Settings() succeeds outside settings tests."""

from collections.abc import Iterator

import pytest

import core.common.db  # noqa: F401  (import side effect: Windows asyncio event-loop policy fix)
from core.common.settings import get_settings

DEFAULT_ENV: dict[str, str] = {
    "APP_ENV": "test",
    "LOG_LEVEL": "INFO",
    "DATABASE_URL": "postgresql+psycopg://datapilot:datapilot@localhost:5432/datapilot_test",
    "REDIS_URL": "redis://localhost:6379/0",
    "S3_ENDPOINT_URL": "http://localhost:9000",
    "S3_ACCESS_KEY": "minioadmin",
    "S3_SECRET_KEY": "minioadmin",
    "S3_BUCKET": "datapilot-test",
    "SECRETS_BACKEND": "local_file",
    "SECRETS_FILE": "/tmp/datapilot-secrets-test.json",
    # A real Fernet key (32 url-safe base64-encoded bytes), not just a 32+ character string --
    # `cryptography.fernet.Fernet` rejects anything else, format included.
    "SECRETS_MASTER_KEY": "TSD8C-YfoYTQy5gKON9nQSPOVKVVzVY-Sx_BwQ4VoDA=",
    "SMTP_HOST": "localhost",
    "SMTP_PORT": "1025",
    "SAMPLE_DB_HOST": "localhost",
    "SAMPLE_DB_PORT": "5433",
    "DP_READER_PASSWORD": "reader-pw",
    "DP_WRITER_PASSWORD": "writer-pw",
}


@pytest.fixture
def base_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for key, value in DEFAULT_ENV.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
