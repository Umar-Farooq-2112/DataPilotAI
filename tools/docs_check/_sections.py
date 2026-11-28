"""Shared parsing of `## <METHOD> <path>` endpoint-doc sections, used by checkers 4 and 5."""

import re
from pathlib import Path

SECTION_RE = re.compile(r"^## (GET|POST|PUT|PATCH|DELETE) (\S+)\s*$", re.MULTILINE)
SUBSECTION_RE = re.compile(r"^### (Request|Response.*|Errors)\s*$", re.MULTILINE)


def doc_sections(endpoints_dir: Path) -> dict[tuple[str, str], tuple[Path, str]]:
    """Maps (METHOD, path) -> (file, section body) for every `## METHOD path` section found."""
    sections: dict[tuple[str, str], tuple[Path, str]] = {}
    if not endpoints_dir.exists():
        return sections
    for path in sorted(endpoints_dir.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        matches = list(SECTION_RE.finditer(text))
        for i, match in enumerate(matches):
            start = match.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            sections[(match.group(1), match.group(2))] = (path, text[start:end])
    return sections


def subsections(body: str) -> dict[str, str]:
    """Maps a `### <heading>` name -> its body within one endpoint-doc section."""
    matches = list(SUBSECTION_RE.finditer(body))
    out: dict[str, str] = {}
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(body)
        out[match.group(1)] = body[start:end]
    return out
