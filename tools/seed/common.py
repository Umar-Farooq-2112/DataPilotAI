"""Shared helpers for downloading and loading sample databases (R9)."""

import hashlib
import subprocess
import urllib.request
from pathlib import Path

CACHE_DIR = Path(".cache")


def download(url: str, dest: Path, sha256: str | None = None) -> Path:
    """Download `url` into `dest` (skipping if cached) and verify its checksum when given."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        print(f"Downloading {url} -> {dest}")
        urllib.request.urlretrieve(url, dest)  # noqa: S310 (fixed, hardcoded source URLs only)
    if sha256 is not None:
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        if digest != sha256:
            dest.unlink(missing_ok=True)
            raise ValueError(f"Checksum mismatch for {dest}: expected {sha256}, got {digest}")
    return dest


def database_exists(name: str) -> bool:
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "deploy/docker-compose.yml",
            "exec",
            "-T",
            "sample-db",
            "psql",
            "-U",
            "postgres",
            "-tAc",
            f"SELECT 1 FROM pg_database WHERE datname = '{name}'",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip() == "1"


def create_database(name: str) -> None:
    subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "deploy/docker-compose.yml",
            "exec",
            "-T",
            "sample-db",
            "psql",
            "-U",
            "postgres",
            "-c",
            f"CREATE DATABASE {name}",
        ],
        check=True,
    )


def drop_database_if_exists(name: str) -> None:
    subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "deploy/docker-compose.yml",
            "exec",
            "-T",
            "sample-db",
            "psql",
            "-U",
            "postgres",
            "-c",
            f"DROP DATABASE IF EXISTS {name}",
        ],
        check=True,
    )


def rename_database(old_name: str, new_name: str) -> None:
    subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "deploy/docker-compose.yml",
            "exec",
            "-T",
            "sample-db",
            "psql",
            "-U",
            "postgres",
            "-c",
            f"ALTER DATABASE {old_name} RENAME TO {new_name}",
        ],
        check=True,
    )


def run_sql_file(database: str, sql_file: Path) -> None:
    with sql_file.open("rb") as handle:
        subprocess.run(
            [
                "docker",
                "compose",
                "-f",
                "deploy/docker-compose.yml",
                "exec",
                "-T",
                "sample-db",
                "psql",
                "-U",
                "postgres",
                "-v",
                "ON_ERROR_STOP=1",
                "-d",
                database,
            ],
            stdin=handle,
            check=True,
        )


def create_roles(database: str, reader_password: str, writer_password: str) -> None:
    roles_sql = Path("tools/seed/roles.sql").read_text()
    script = roles_sql.replace("{{reader_password}}", reader_password).replace(
        "{{writer_password}}", writer_password
    )
    subprocess.run(
        [
            "docker",
            "compose",
            "-f",
            "deploy/docker-compose.yml",
            "exec",
            "-T",
            "sample-db",
            "psql",
            "-U",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-d",
            database,
        ],
        input=script,
        text=True,
        check=True,
    )
