"""JSON extraction, validation and the repair-retry message (R4)."""

import pytest

from core.llm_gateway.structured_output import (
    NoJSONFound,
    extract_first_json_value,
    instruction_suffix,
    make_strict,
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


# make_strict (reproduces a real bug: kb_meanings' hand-written RESPONSE_SCHEMA, same as every
# other hand-written schema in the codebase, has optional properties and no
# `additionalProperties: false` - a real Azure/OpenAI call 400'd immediately with "strict" mode
# before the model ever ran, since OpenAI/Azure require every property required and
# additionalProperties: false at every object level).
NON_STRICT_SCHEMA = {
    "type": "object",
    "properties": {
        "table": {
            "type": "object",
            "properties": {
                "description": {"type": "string"},
                "role": {"type": "string", "enum": ["fact", "dimension"]},
            },
            "required": ["description", "role"],
        },
        "columns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "unit": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    "required": ["table", "columns"],
}


def test_make_strict_sets_additional_properties_false_at_every_object_level() -> None:
    strict = make_strict(NON_STRICT_SCHEMA)
    assert strict["additionalProperties"] is False
    assert strict["properties"]["table"]["additionalProperties"] is False
    assert strict["properties"]["columns"]["items"]["additionalProperties"] is False


def test_make_strict_requires_every_property_including_originally_optional_ones() -> None:
    strict = make_strict(NON_STRICT_SCHEMA)
    assert set(strict["properties"]["columns"]["items"]["required"]) == {"name", "unit"}


def test_make_strict_widens_a_previously_optional_propertys_type_to_admit_null() -> None:
    strict = make_strict(NON_STRICT_SCHEMA)
    unit = strict["properties"]["columns"]["items"]["properties"]["unit"]
    assert unit["type"] == ["string", "null"]


def test_make_strict_leaves_an_originally_required_propertys_type_untouched() -> None:
    strict = make_strict(NON_STRICT_SCHEMA)
    name = strict["properties"]["columns"]["items"]["properties"]["name"]
    assert name["type"] == "string"


def test_make_strict_is_idempotent_on_an_already_strict_schema() -> None:
    once = make_strict(NON_STRICT_SCHEMA)
    assert make_strict(once) == once


def test_make_strict_does_not_mutate_the_input_schema() -> None:
    import copy

    original = copy.deepcopy(NON_STRICT_SCHEMA)
    make_strict(NON_STRICT_SCHEMA)
    assert NON_STRICT_SCHEMA == original
