"""Checker 8: a single Alembic head; upgrade then downgrade works on a throwaway database."""

import os
import subprocess
import sys
from pathlib import Path

MINIMAL_ENV: dict[str, str] = {
    "APP_ENV": "test",
    "LOG_LEVEL": "INFO",
    "REDIS_URL": "redis://localhost:6379/0",
    "S3_ENDPOINT_URL": "http://localhost:9000",
    "S3_ACCESS_KEY": "minioadmin",
    "S3_SECRET_KEY": "minioadmin",
    "S3_BUCKET": "datapilot-docscheck",
    "SECRETS_BACKEND": "local_file",
    "SECRETS_FILE": "/tmp/datapilot-secrets-docscheck.json",
    "SECRETS_MASTER_KEY": "docscheck-master-key-0123456789",
    "SMTP_HOST": "localhost",
    "SMTP_PORT": "1025",
    "SAMPLE_DB_HOST": "localhost",
    "SAMPLE_DB_PORT": "5433",
    "DP_READER_PASSWORD": "reader-pw",
    "DP_WRITER_PASSWORD": "writer-pw",
}


def check_single_head(config_path: Path | None = None) -> list[str]:
    args = [sys.executable, "-m", "alembic"]
    if config_path is not None:
        args += ["-c", str(config_path)]
    args.append("heads")
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        return [f"`alembic heads` failed: {result.stdout}{result.stderr}"]
    heads = [line for line in result.stdout.splitlines() if line.strip()]
    if len(heads) != 1:
        return [f"expected exactly one Alembic head, found {len(heads)}: {heads}"]
    return []


def check_upgrade_downgrade() -> list[str]:
    from testcontainers.community.postgres import PostgresContainer

    with PostgresContainer(
        "postgres:16-alpine", username="postgres", password="postgres", dbname="docscheck"
    ) as postgres:
        env = dict(os.environ)
        for key, value in MINIMAL_ENV.items():
            env.setdefault(key, value)
        env["DATABASE_URL"] = postgres.get_connection_url().replace("psycopg2", "psycopg")

        for args in (["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]):
            result = subprocess.run(
                [sys.executable, "-m", "alembic", *args],
                env=env,
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                return [f"`alembic {' '.join(args)}` failed: {result.stdout}{result.stderr}"]
    return []


def check(run_upgrade_downgrade: bool = True, config_path: Path | None = None) -> list[str]:
    problems = check_single_head(config_path)
    if problems:
        return problems
    if run_upgrade_downgrade:
        problems += check_upgrade_downgrade()
    return problems


if __name__ == "__main__":
    issues = check()
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
