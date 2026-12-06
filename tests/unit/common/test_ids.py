import re

import pytest

from core.common.ids import VALID_PREFIXES, InvalidId, new_id, parse_id

ULID_RE = re.compile(r"^run_[0-9A-HJKMNP-TV-Z]{26}$")


def test_new_id_matches_expected_format() -> None:
    value = new_id("run")
    assert ULID_RE.match(value), value


def test_new_id_rejects_unknown_kind() -> None:
    with pytest.raises(InvalidId):
        new_id("bogus")  # type: ignore[arg-type]


def test_100000_ids_are_unique_and_non_decreasing() -> None:
    ids = [new_id("run") for _ in range(100_000)]
    assert len(set(ids)) == len(ids)
    assert ids == sorted(ids)


def test_parse_id_accepts_a_valid_id() -> None:
    value = new_id("ten")
    assert parse_id(value, "ten") == value


def test_parse_id_rejects_wrong_prefix() -> None:
    value = new_id("ten")
    with pytest.raises(InvalidId):
        parse_id(value, "usr")


def test_parse_id_rejects_wrong_length() -> None:
    with pytest.raises(InvalidId):
        parse_id("ten_ABCDEF", "ten")


def test_parse_id_rejects_lowercase() -> None:
    value = new_id("ten")
    with pytest.raises(InvalidId):
        parse_id(value.lower(), "ten")


def test_parse_id_rejects_invalid_crockford_chars() -> None:
    # I, L, O, U are excluded from Crockford base32.
    bad = "ten_" + "I" * 26
    with pytest.raises(InvalidId):
        parse_id(bad, "ten")


def test_every_table_prefix_from_r2_is_valid() -> None:
    expected = {
        "ten",
        "usr",
        "prj",
        "conn",
        "snap",
        "ki",
        "sug",
        "agt",
        "wf",
        "trg",
        "run",
        "stp",
        "att",
        "q",
        "se",
        "apr",
        "und",
        "llm",
        "mr",
        "mp",
        "cost",
        "nch",
        "ntf",
        "ep",
        "aud",
        "prep",  # SPEC-012 R7: practice_reports
        "mcp",  # SPEC-013 R1: mcp_calls
        "bud",  # SPEC-014 R2: budgets
        "whd",  # SPEC-019 R4: tool_webhook_deliveries
    }
    assert VALID_PREFIXES == expected
