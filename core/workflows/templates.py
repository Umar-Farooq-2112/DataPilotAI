"""Text templates (R6): `{{ path }}` substitution only, no logic. Used in `notify.message`,
`notify.title`, `approval.message` and `ai_step.task`.

- `\\{{` escapes a literal `{{`.
- A path inside `{{ }}` is the same grammar as a bare `path` in `core/workflows/expressions.py`
  (`IDENT ("." IDENT | "[" INT "]")*`); anything else (an operator, a function call, `and`/`or`) is
  a `bad_expression` at validation time, because R6 allows substitution only, not expressions.
- `null` renders as an empty string.
- A missing path is an error at run time (`PathNotFound`) and a validation error
  (`unresolved_path`/`scope_violation`) when statically provable (checked by the caller using the
  same `Scope` as `core/workflows/expressions.py`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from core.workflows.expressions import (
    ExpressionSyntaxError,
    Path,
    _Parser,
    _resolve_path,
    _tokenize,
)

_PLACEHOLDER_RE = re.compile(r"\\\{\{|\{\{(.*?)\}\}", re.DOTALL)


class TemplateError(Exception):
    """Raised when a `{{ }}` block does not contain a single bare path."""


@dataclass(frozen=True)
class TemplatePath:
    text: str
    path: Path


def extract_paths(template: str) -> list[TemplatePath]:
    """Parse every `{{ path }}` block in `template` and return its `Path`. Raises `TemplateError`
    if a block contains anything other than a single bare path (for example an expression)."""
    paths: list[TemplatePath] = []
    for match in _PLACEHOLDER_RE.finditer(template):
        if match.group(0) == "\\{{":
            continue
        inner = match.group(1).strip()
        if not inner:
            raise TemplateError("empty {{ }} block")
        try:
            tokens = _tokenize(inner)
            parser = _Parser(tokens, inner)
            node = parser.parse_path()
            if not parser.at("EOF"):
                raise ExpressionSyntaxError("trailing content after path")
        except ExpressionSyntaxError as exc:
            raise TemplateError(f"{{{{ {inner} }}}} is not a bare path: {exc}") from exc
        if not isinstance(node, Path):
            raise TemplateError(f"{{{{ {inner} }}}} is not a bare path")
        paths.append(TemplatePath(text=inner, path=node))
    return paths


def render(template: str, context: Mapping[str, Any]) -> str:
    """Render `template`, substituting every `{{ path }}` with its resolved value (`null` -> `""`).
    Raises `PathNotFound` if a path cannot be resolved."""
    out: list[str] = []
    pos = 0
    for match in _PLACEHOLDER_RE.finditer(template):
        out.append(template[pos : match.start()])
        if match.group(0) == "\\{{":
            out.append("{{")
        else:
            inner = match.group(1).strip()
            tokens = _tokenize(inner)
            parser = _Parser(tokens, inner)
            node = parser.parse_path()
            if not isinstance(node, Path):  # pragma: no cover - validated earlier
                raise TemplateError(f"{{{{ {inner} }}}} is not a bare path")
            value = _resolve_path(node, context)
            out.append("" if value is None else _stringify(value))
        pos = match.end()
    out.append(template[pos:])
    return "".join(out)


def _stringify(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
