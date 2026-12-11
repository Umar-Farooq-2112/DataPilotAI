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
    # core/notifications (SPEC-010 R10)
    smtp_from: str = "datapilot@localhost"
    smtp_security: Literal["none", "starttls", "tls"] = "none"
    public_base_url: str = "http://localhost:3000"
    notify_on_run_failure: bool = True
    webhook_timeout_s: float = 10

    sample_db_host: str
    sample_db_port: int
    dp_reader_password: SecretStr
    dp_writer_password: SecretStr

    # SPEC-003 R10: auth and session settings.
    session_ttl_hours: float = 12
    login_max_attempts: int = 5
    cookie_secure: bool | None = None
    admin_email: str | None = None
    admin_password: SecretStr | None = None

    # core/db_gateway, core/connectors/postgres (SPEC-005 R12)
    db_pool_max: int = 5
    db_statement_timeout_ms: int = 30_000
    db_max_plan_cost: float = 1_000_000
    db_max_plan_rows: int = 10_000_000
    allow_private_hosts: bool = False

    # core/llm_gateway (SPEC-004 R11)
    llm_cache_ttl_s: int = 3600
    llm_run_budget_usd: float | None = None
    llm_budget_enforce: bool = False
    llm_live_tests: bool = False

    # tools/kb_eval (SPEC-020 R5): caps one eval invocation (which may drive several engine
    # runs across several databases), separate from llm_run_budget_usd which caps one run.
    eval_budget_usd: float | None = None

    # core/engine, apps/worker (SPEC-007 R17)
    worker_concurrency: int = 4
    step_lease_seconds: int = 30
    step_heartbeat_seconds: int = 10
    step_max_attempts: int = 3
    run_max_duration_seconds: int = 3_600
    run_max_steps: int = 10_000
    step_inline_max_bytes: int = 65_536
    scheduler_grace_seconds: int = 600
    ai_step_max_input_chars: int = 60_000

    # core/analyzer (SPEC-008 R14)
    analyzer_sample_policy: Literal["stats_only", "masked_pii", "raw"] = "masked_pii"
    analyzer_sample_rows: int = 10_000
    analyzer_full_scan_max_rows: int = 1_000_000
    analyzer_query_timeout_ms: int = 10_000
    analyzer_max_concurrency: int = 5
    #: SPEC-018: when true, a connection's analysis runs automatically once it first tests
    #: `ready`, and MCP endpoint/tool creation is blocked until that analysis has succeeded.
    #: `false` restores pre-SPEC-018 behavior (analysis stays a manual, optional step).
    require_connection_analysis: bool = True

    # core/policy, core/undo, core/connectors/postgres (SPEC-009 R13)
    write_preview_max_rows: int = 1_000
    write_row_limit_approve: int = 1_000
    write_row_limit_block: int = 10_000
    approval_default_timeout_seconds: int = 7 * 86_400
    undo_batch_size: int = 500
    #: when true, a policy decision of "approve" auto-applies immediately instead of pausing for
    #: a human - for a high-volume write workload (e.g. an e-commerce MCP integration) where a
    #: human reviewing every bulk update isn't viable. "block" decisions (DELETE/DDL, over the
    #: hard row limit, a non-soft confirmed rule violation) still fail closed regardless.
    auto_apply_writes: bool = False

    #: when true, the agent/workflow/suggestion/notification API routes are disabled
    #: (404) and the web UI only shows connections, the knowledge map, MCP endpoints, runs and
    #: approvals - the product scoped down to "connect a database, build an MCP server on it".
    mcp_only_mode: bool = False

    # core/builder (SPEC-011 R10)
    suggest_llm_extras: bool = True
    builder_max_repairs: int = 3
    builder_max_tables: int = 15

    # core/practice (SPEC-012 R12)
    practice_admin_url: str = "postgresql://dp_admin:dp_admin@localhost:5434/postgres"
    practice_max_tables: int = 40
    practice_max_rows_per_table: int = 50_000
    practice_max_rows_total: int = 500_000
    practice_max_concurrent: int = 2
    practice_copy_ttl_hours: int = 24

    # core/channels/mcp (SPEC-013 R11)
    mcp_allowed_hosts: str = "localhost,127.0.0.1"
    mcp_statement_timeout_ms: int = 10_000
    mcp_write_wait_ms: int = 3_000
    mcp_max_write_steps: int = 20  # SPEC-022 R2
    mcp_write_row_limit: int | None = None  # SPEC-022 R5: unset = no cap
    mcp_rate_limit_per_min: int = 60
    mcp_auto_disable_on_abuse: bool = False
    mcp_public_url: str = "http://localhost:8001"

    # core/observability (SPEC-014 R6): empty OTEL_EXPORTER_OTLP_ENDPOINT disables export entirely
    # -- everything still runs and logs (AC12).
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "datapilot-api"
    otel_sampling_ratio: float = 1.0
    metrics_enabled: bool = True
    grafana_url: str | None = None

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
