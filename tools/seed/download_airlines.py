"""Download the Postgres Pro airlines demo (3-month size, ~1.3 GB) into .cache/airlines/ (R9).

Source: postgrespro.com/education/demodb (MIT). Verify the download link still resolves before
relying on `make seed-large` — the vendor occasionally moves these archives.
"""

from pathlib import Path

from tools.seed.common import CACHE_DIR, download

URL = "https://edu.postgrespro.com/demo-small-en.zip"
ARCHIVE_FILE = CACHE_DIR / "airlines" / "demo-small-en.zip"


def fetch() -> Path:
    return download(URL, ARCHIVE_FILE)


if __name__ == "__main__":
    fetch()
