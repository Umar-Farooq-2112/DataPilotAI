"""Uvicorn entrypoint for the api process: `uvicorn apps.api.main:app`."""

from core.common.settings import get_settings
from core.observability import otel_setup
from core.observability.logging import configure_logging, get_logger

_settings = get_settings()
configure_logging(_settings.log_level)
otel_setup.configure(_settings)

from apps.api.app import create_app  # noqa: E402  (after logging is configured)

app = create_app()

# SPEC-003 R1: in prod, warn (never fail startup) if the admin password still looks like the
# .env.example placeholder, since that file's value is public and must never run in production.
_PLACEHOLDER_MARKER = "change-me"
if _settings.app_env == "prod" and _settings.admin_password is not None:
    if _PLACEHOLDER_MARKER in _settings.admin_password.get_secret_value().lower():
        get_logger(__name__).warning(
            "ADMIN_PASSWORD still looks like the .env.example placeholder in APP_ENV=prod."
        )
