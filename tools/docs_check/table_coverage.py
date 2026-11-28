"""Checker 9: every table in the SQLAlchemy metadata appears in docs/architecture/data-model.md,
and every table named there exists in the metadata (R10)."""

import re
from pathlib import Path

# A markdown table row whose first cell is an inline-code table name: | `table_name` | ... |
_TABLE_CELL_RE = re.compile(r"^\|\s*`([a-z][a-z0-9_]*)`\s*\|", re.MULTILINE)


def tables_mentioned_in_doc(doc_path: Path) -> set[str]:
    text = doc_path.read_text(encoding="utf-8")
    return set(_TABLE_CELL_RE.findall(text))


def check(metadata_table_names: set[str], doc_path: Path) -> list[str]:
    if not doc_path.exists():
        return [f"{doc_path}: does not exist"]
    documented = tables_mentioned_in_doc(doc_path)
    problems: list[str] = []
    for table in sorted(metadata_table_names - documented):
        problems.append(f"table `{table}` is not documented in {doc_path}")
    for table in sorted(documented - metadata_table_names):
        problems.append(f"{doc_path} documents table `{table}`, which has no matching model")
    return problems


if __name__ == "__main__":
    import sys

    from core.common.registry import Base

    issues = check(set(Base.metadata.tables.keys()), Path("docs/architecture/data-model.md"))
    for issue in issues:
        print(issue)
    sys.exit(1 if issues else 0)
