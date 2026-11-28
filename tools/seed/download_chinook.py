"""Download the Chinook sample database dump into .cache/chinook/ (R9).

Source: github.com/lerocha/chinook-database (see the repo's LICENSE). No checksums are
published upstream, so none are verified here.
"""

from pathlib import Path

from tools.seed.common import CACHE_DIR, download

URL = (
    "https://raw.githubusercontent.com/lerocha/chinook-database/master/"
    "ChinookDatabase/DataSources/Chinook_PostgreSql.sql"
)
DUMP_FILE = CACHE_DIR / "chinook" / "Chinook_PostgreSql.sql"


def fetch() -> Path:
    return download(URL, DUMP_FILE)


if __name__ == "__main__":
    fetch()
