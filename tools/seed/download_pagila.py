"""Download the Pagila sample database dump into .cache/pagila/ (R9).

Source: github.com/devrimgunduz/pagila (PostgreSQL License). No checksums are published
upstream, so none are verified here. Pinned to the `pagila-v3.0.0` tag: Pagila 4.0+ raises its
minimum Postgres version to 18 (it uses the built-in `uuidv7()`), but sample-db runs Postgres 16
per docs/architecture/overview.md.
"""

from pathlib import Path

from tools.seed.common import CACHE_DIR, download

BASE_URL = "https://raw.githubusercontent.com/devrimgunduz/pagila/pagila-v3.0.0"
SCHEMA_FILE = CACHE_DIR / "pagila" / "pagila-schema.sql"
DATA_FILE = CACHE_DIR / "pagila" / "pagila-data.sql"


def fetch() -> tuple[Path, Path]:
    schema = download(f"{BASE_URL}/pagila-schema.sql", SCHEMA_FILE)
    data = download(f"{BASE_URL}/pagila-data.sql", DATA_FILE)
    return schema, data


if __name__ == "__main__":
    fetch()
