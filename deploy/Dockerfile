# Shared backend image for apps/api, apps/worker and apps/mcp (R3). The command differs per
# service via docker-compose's `command:`.
FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.29 /uv /uvx /usr/local/bin/

COPY pyproject.toml uv.lock ./
# A longer timeout than uv's 30s default: several transitive wheels (e.g. rpds-py, pyasn1-modules)
# are large enough to time out on a slow connection otherwise. The cache mount means a retry after
# a corrupted download (a flaky network can truncate a gzip stream) only re-fetches that one wheel.
ENV UV_HTTP_TIMEOUT=120
RUN --mount=type=cache,target=/root/.cache/uv uv sync --no-dev --no-install-project

COPY core ./core
COPY apps ./apps
COPY tools ./tools
COPY migrations ./migrations
COPY config ./config
COPY alembic.ini ./

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
