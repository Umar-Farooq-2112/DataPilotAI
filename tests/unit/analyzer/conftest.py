"""Shared test helpers for `tests/unit/analyzer/*` (SPEC-008)."""

from core.common.settings import Settings


def make_settings(**overrides: object) -> Settings:
    base: dict[str, object] = dict(
        app_env="test",
        log_level="INFO",
        database_url="postgresql+psycopg://x/x",
        redis_url="redis://x",
        s3_endpoint_url="http://x",
        s3_access_key="x",
        s3_secret_key="x",
        s3_bucket="x",
        secrets_backend="local_file",
        secrets_file="/tmp/x",
        secrets_master_key="x" * 32,
        smtp_host="x",
        smtp_port=25,
        sample_db_host="x",
        sample_db_port=5432,
        dp_reader_password="x",
        dp_writer_password="x",
    )
    base.update(overrides)
    return Settings(**base)
