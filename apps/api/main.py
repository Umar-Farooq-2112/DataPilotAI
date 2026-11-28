"""Uvicorn entrypoint for the api process: `uvicorn apps.api.main:app`."""

from core.common.settings import get_settings
from core.observability.logging import configure_logging

configure_logging(get_settings().log_level)

from apps.api.app import create_app  # noqa: E402  (after logging is configured)

app = create_app()
