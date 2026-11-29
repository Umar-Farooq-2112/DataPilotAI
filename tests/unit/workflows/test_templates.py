"""R6/AC7: `{{ path }}` substitution only, `\\{{` escapes, `null` renders empty, an expression
inside `{{ }}` is rejected."""

import pytest

from core.workflows import templates
from core.workflows.expressions import PathNotFound

CTX = {"find": {"row_count": 3, "note": None}, "each": {"item": {"order_id": "o1"}}}


def test_substitutes_a_bare_path() -> None:
    assert templates.render("Count: {{ find.row_count }}", CTX) == "Count: 3"


def test_substitutes_multiple_paths() -> None:
    out = templates.render("{{ each.item.order_id }} has {{ find.row_count }} rows", CTX)
    assert out == "o1 has 3 rows"


def test_escape_renders_literal_braces() -> None:
    assert templates.render(r"literal \{{ not a path }}", CTX) == "literal {{ not a path }}"


def test_null_renders_as_empty_string() -> None:
    assert templates.render("note: [{{ find.note }}]", CTX) == "note: []"


def test_plain_text_without_placeholders_is_unchanged() -> None:
    assert templates.render("no placeholders here", CTX) == "no placeholders here"


def test_missing_path_raises_at_render_time() -> None:
    with pytest.raises(PathNotFound):
        templates.render("{{ ghost.field }}", CTX)


def test_expression_inside_braces_is_rejected() -> None:
    with pytest.raises(templates.TemplateError):
        templates.extract_paths("{{ 1 + 1 }}")
    with pytest.raises(templates.TemplateError):
        templates.extract_paths("{{ find.row_count > 0 }}")


def test_empty_braces_rejected() -> None:
    with pytest.raises(templates.TemplateError):
        templates.extract_paths("{{ }}")


def test_extract_paths_returns_every_path() -> None:
    paths = templates.extract_paths("{{ find.row_count }} and {{ each.item.order_id }}")
    assert [p.text for p in paths] == ["find.row_count", "each.item.order_id"]
