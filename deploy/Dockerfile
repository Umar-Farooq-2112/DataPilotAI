# Shared backend image for apps/api, apps/worker and apps/mcp (R3). The command differs per
# service via docker-compose's `command:`.
FROM python:3.12-slim

WORKDIR /app

COPY --from=ghcr.io/astral-sh/uv:0.5.29 /uv /uvx /usr/local/bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --no-install-project

COPY core ./core
COPY apps ./apps
COPY tools ./tools
COPY migrations ./migrations
COPY alembic.ini ./

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
