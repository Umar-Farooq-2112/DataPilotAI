"""Checker 7: in CI, the pull request description contains SPEC-\\d{3} for a spec whose status
is `approved` or `implemented`."""

import re
from pathlib import Path

SPEC_ID_RE = re.compile(r"SPEC-(\d{3})")
STATUS_RE = re.compile(r"^status:\s*(\S+)", re.MULTILINE)
VALID_STATUSES = {"approved", "implemented"}


def _spec_status(specs_dir: Path, spec_id: str) -> str | None:
    matches = list(specs_dir.glob(f"SPEC-{spec_id}-*.md"))
    if not matches:
        return None
    text = matches[0].read_text(encoding="utf-8")
    front_matter = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    if front_matter is None:
        return None
    status_match = STATUS_RE.search(front_matter.group(1))
    return status_match.group(1) if status_match else None


def check(pr_body: str, specs_dir: Path) -> list[str]:
    ids = SPEC_ID_RE.findall(pr_body or "")
    if not ids:
        return ["pull request description must mention a spec id (SPEC-NNN)"]
    for spec_id in ids:
        if _spec_status(specs_dir, spec_id) in VALID_STATUSES:
            return []
    return [
        f"none of the referenced spec id(s) {sorted(set(ids))} is `approved` or `implemented` "
        f"(checked {specs_dir})"
    ]


if __name__ == "__main__":
    import os
    import sys

    issues = check(os.environ.get("PR_BODY", ""), Path("docs/specs"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
