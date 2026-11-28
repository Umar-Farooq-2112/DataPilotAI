"""Checker 1: every docs/**/*.md has front matter with status, owner, last_reviewed, purpose."""

import re
from pathlib import Path

REQUIRED_FIELDS = ("status", "owner", "last_reviewed", "purpose")
FRONT_MATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)


def check(docs_dir: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted(docs_dir.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        match = FRONT_MATTER_RE.match(text)
        if match is None:
            problems.append(
                f"{path}: missing front matter (--- status/owner/last_reviewed/purpose ---)"
            )
            continue
        body = match.group(1)
        missing = [
            field for field in REQUIRED_FIELDS if not re.search(rf"^{field}:", body, re.MULTILINE)
        ]
        if missing:
            problems.append(f"{path}: front matter missing field(s): {', '.join(missing)}")
    return problems


if __name__ == "__main__":
    import sys

    issues = check(Path("docs"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
