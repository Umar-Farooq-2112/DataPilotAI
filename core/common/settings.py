"""Typed application settings loaded from environment variables only."""

from functools import lru_cache
from typing import Any, Literal

from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict


class SettingsError(RuntimeError):
    """Raised when required settings are missing or invalid, naming every offending variable."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    app_env: Literal["local", "test", "prod"]
    log_level: str
    log_llm_content: bool = False

    database_url: str
    redis_url: str

    s3_endpoint_url: str
    s3_access_key: str
    s3_secret_key: SecretStr
    s3_bucket: str

    secrets_backend: Literal["local_file"]
    secrets_file: str
    secrets_master_key: SecretStr

    smtp_host: str
    smtp_port: int

    sample_db_host: str
    sample_db_port: int
    dp_reader_password: SecretStr
    dp_writer_password: SecretStr

    # core/llm_gateway (SPEC-004 R11)
    llm_cache_ttl_s: int = 3600
    llm_run_budget_usd: float | None = None
    llm_budget_enforce: bool = False
    llm_live_tests: bool = False

    def __init__(self, **data: Any) -> None:
        try:
            super().__init__(**data)
        except ValidationError as exc:
            names = sorted({str(error["loc"][0]).upper() for error in exc.errors() if error["loc"]})
            raise SettingsError(
                f"Invalid or missing settings: {', '.join(names)}" if names else str(exc)
            ) from exc


@lru_cache
def get_settings() -> Settings:
    return Settings()
