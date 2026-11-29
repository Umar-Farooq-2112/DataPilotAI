"""JSON extraction, validation and the repair-retry message (R4)."""

import pytest

from core.llm_gateway.structured_output import (
    NoJSONFound,
    extract_first_json_value,
    instruction_suffix,
    repair_message,
    strip_code_fences,
    validate,
)

SCHEMA = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    "required": ["name", "age"],
}


def test_strip_code_fences_removes_a_fenced_block() -> None:
    assert strip_code_fences('```json\n{"a": 1}\n```') == '{"a": 1}'


def test_strip_code_fences_is_a_noop_without_fences() -> None:
    assert strip_code_fences('{"a": 1}') == '{"a": 1}'


def test_extract_plain_json() -> None:
    assert extract_first_json_value('{"name": "a", "age": 1}') == {"name": "a", "age": 1}


def test_extract_json_with_surrounding_prose() -> None:
    text = 'Sure, here you go:\n```json\n{"name": "a", "age": 1}\n```\nLet me know if needed.'
    assert extract_first_json_value(text) == {"name": "a", "age": 1}


def test_extract_json_ignores_braces_inside_strings() -> None:
    text = '{"name": "a{b}c", "age": 1}'
    assert extract_first_json_value(text) == {"name": "a{b}c", "age": 1}


def test_extract_raises_when_nothing_parses() -> None:
    with pytest.raises(NoJSONFound):
        extract_first_json_value("not json at all")


def test_validate_returns_no_errors_for_a_valid_document() -> None:
    assert validate({"name": "a", "age": 1}, SCHEMA) == []


def test_validate_reports_missing_and_wrong_type_fields() -> None:
    errors = validate({"age": "not a number"}, SCHEMA)
    assert any("age" in e for e in errors)
    assert any("name" in e for e in errors)


def test_instruction_suffix_embeds_the_schema() -> None:
    suffix = instruction_suffix(SCHEMA)
    assert "JSON Schema" in suffix
    assert '"name"' in suffix


def test_repair_message_lists_every_error() -> None:
    msg = repair_message(["a: bad", "b: also bad"])
    assert "a: bad" in msg
    assert "b: also bad" in msg
