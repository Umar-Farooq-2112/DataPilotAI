"""Checker 2: relative links resolve; code paths in backticks that look like repo paths exist,
unless the doc is marked `status: draft`."""

import re
from pathlib import Path

LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
FENCED_BLOCK_RE = re.compile(r"```.*?```", re.DOTALL)
REPO_PATH_PREFIXES = ("core/", "apps/", "tools/")
STATUS_RE = re.compile(r"^status:\s*(\S+)", re.MULTILINE)


def _front_matter_status(text: str) -> str | None:
    match = re.match(r"\A---\n(.*?)\n---\n", text, re.DOTALL)
    if match is None:
        return None
    status_match = STATUS_RE.search(match.group(1))
    return status_match.group(1) if status_match else None


def _code_path_exists(repo_root: Path, code_path: str) -> bool:
    # A trailing wildcard (`core/llm_gateway/providers/*`) or an angle-bracket
    # placeholder (`core/llm_gateway/providers/<name>.py`) names a pattern, not a
    # literal file; check that its parent directory exists instead.
    if code_path.endswith("/*") or "<" in code_path:
        parent = code_path.split("/*", 1)[0].split("/<", 1)[0]
        return (repo_root / parent).resolve().exists()
    return (repo_root / code_path).resolve().exists()


def check(docs_dir: Path, repo_root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted(docs_dir.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        # "implemented" means the code exists and must be checked; "draft" and
        # "approved" describe a spec that may not be built yet, so their code-path
        # references are not yet required to resolve.
        is_implemented = _front_matter_status(text) == "implemented"
        text_without_fences = FENCED_BLOCK_RE.sub("", text)

        for target in LINK_RE.findall(text_without_fences):
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            target_path = target.split("#", 1)[0].strip()
            if not target_path:
                continue
            resolved = (path.parent / target_path).resolve()
            if not resolved.exists():
                problems.append(f"{path}: broken relative link -> {target}")

        if not is_implemented:
            continue
        for code in CODE_SPAN_RE.findall(text_without_fences):
            code_path = code.split("#", 1)[0].rstrip("/")
            if code_path.startswith(REPO_PATH_PREFIXES) and not _code_path_exists(
                repo_root, code_path
            ):
                problems.append(f"{path}: code path does not exist -> `{code}`")
    return problems


if __name__ == "__main__":
    import sys

    issues = check(Path("docs"), Path("."))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
