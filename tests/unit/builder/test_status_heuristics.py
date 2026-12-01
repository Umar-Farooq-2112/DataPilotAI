"""Unit tests for `core/builder/status_heuristics.py` (SPEC-011 R3.2/R3.9)."""

from core.builder.status_heuristics import explicit_followup_value, non_terminal_values


def test_non_terminal_values_excludes_known_terminal_names() -> None:
    values = ["pending", "shipped", "completed"]
    assert non_terminal_values(values) == ["pending", "shipped"]


def test_non_terminal_values_falls_back_to_all_but_last() -> None:
    values = ["draft", "active", "archived_custom"]
    assert non_terminal_values(values) == ["draft", "active"]


def test_explicit_followup_value_matches_by_name() -> None:
    assert explicit_followup_value(["pending", "needs_followup", "done"]) == "needs_followup"
    assert explicit_followup_value(["pending", "follow-up", "done"]) == "follow-up"


def test_explicit_followup_value_none_when_absent() -> None:
    assert explicit_followup_value(["pending", "shipped", "completed"]) is None
