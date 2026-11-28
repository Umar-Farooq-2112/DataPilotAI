"""Orchestrates `make seed` / `make seed-large` (R9): download, load and grant roles."""

import argparse
import zipfile

from core.common.settings import get_settings
from tools.seed import download_airlines, download_chinook, download_pagila
from tools.seed.common import create_database, create_roles, database_exists, run_sql_file


def _grant_roles(database: str) -> None:
    settings = get_settings()
    create_roles(
        database,
        settings.dp_reader_password.get_secret_value(),
        settings.dp_writer_password.get_secret_value(),
    )


def load_pagila() -> None:
    schema, data = download_pagila.fetch()
    if not database_exists("pagila"):
        create_database("pagila")
        run_sql_file("pagila", schema)
        run_sql_file("pagila", data)
    _grant_roles("pagila")


def load_chinook() -> None:
    # Chinook's own dump drops and recreates its database (`\c chinook` partway through),
    # so it must be run against a different default database, not pre-created by us.
    dump = download_chinook.fetch()
    run_sql_file("postgres", dump)
    _grant_roles("chinook")


def load_airlines() -> None:
    archive = download_airlines.fetch()
    with zipfile.ZipFile(archive) as zf:
        sql_name = next(name for name in zf.namelist() if name.endswith(".sql"))
        zf.extractall(archive.parent)
    sql_file = archive.parent / sql_name
    if not database_exists("airlines"):
        create_database("airlines")
        run_sql_file("airlines", sql_file)
    _grant_roles("airlines")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--large", action="store_true", help="also load the airlines demo (make seed-large)"
    )
    args = parser.parse_args()

    load_pagila()
    load_chinook()
    if args.large:
        load_airlines()


if __name__ == "__main__":
    main()
