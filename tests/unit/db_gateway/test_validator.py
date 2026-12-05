"""The SQL validator corpus (SPEC-005 R6, acceptance #5): at least 40 allowed and 60 rejected
statements in `tests/fixtures/sql/`, each getting its expected verdict and rejection `code`."""

import json
from pathlib import Path

import pytest
import sqlglot
from hypothesis import given
from hypothesis import strategies as st

from core.connectors.base import ValidatedSQL
from core.db_gateway.validator import (
    FUNCTION_NOT_ALLOWED,
    MAX_NESTING_DEPTH,
    SqlRejected,
    validate_sql,
)

FIXTURES_DIR = Path(__file__).parent.parent.parent / "fixtures" / "sql"

# The Chinook-shaped table set the corpus is written against (R6 acceptance #6 runs the same
# corpus against a real seeded Chinook database with dp_reader).
ALLOWED_TABLES = frozenset(
    {
        "public.album",
        "public.artist",
        "public.customer",
        "public.employee",
        "public.genre",
        "public.invoice",
        "public.invoice_line",
        "public.media_type",
        "public.playlist",
        "public.playlist_track",
        "public.track",
    }
)


def _load(name: str) -> list[dict[str, object]]:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


ALLOWED_CASES = _load("allowed.json")
REJECTED_CASES = _load("rejected.json")


def test_corpus_has_the_minimum_required_size() -> None:
    assert len(ALLOWED_CASES) >= 40, "R6 acceptance #5 requires at least 40 allowed statements"
    assert len(REJECTED_CASES) >= 60, "R6 acceptance #5 requires at least 60 rejected statements"


@pytest.mark.parametrize("case", ALLOWED_CASES, ids=lambda c: c["name"])
def test_allowed_corpus_statement_is_accepted(case: dict[str, object]) -> None:
    sql = case["sql"]
    params = case.get("params", {})
    assert isinstance(sql, str)
    assert isinstance(params, dict)

    result = validate_sql(sql, allowed_tables=ALLOWED_TABLES, params=params)

    assert isinstance(result, ValidatedSQL)
    assert result.statement_type == "select"
    assert result.param_names == frozenset(params.keys())
    # Defense in depth: whatever the original text looked like (a semicolon may legitimately
    # appear inside a string literal, as in the dollar-quoting case), the *normalized* SQL must
    # still parse back to exactly one statement, never a stacked query.
    reparsed = [
        s for s in sqlglot.parse(result.normalized_sql, dialect="postgres") if s is not None
    ]
    assert len(reparsed) == 1


@pytest.mark.parametrize("case", REJECTED_CASES, ids=lambda c: c["name"])
def test_rejected_corpus_statement_fails_with_expected_code(case: dict[str, object]) -> None:
    sql = case["sql"]
    params = case.get("params", {})
    expected_code = case["code"]
    assert isinstance(sql, str)
    assert isinstance(params, dict)

    with pytest.raises(SqlRejected) as exc_info:
        validate_sql(sql, allowed_tables=ALLOWED_TABLES, params=params)

    assert exc_info.value.code == expected_code


def test_sql_rejected_carries_code_and_message() -> None:
    with pytest.raises(SqlRejected) as exc_info:
        validate_sql("DROP TABLE customer", allowed_tables=ALLOWED_TABLES, params={})
    assert exc_info.value.code == "not_select"
    assert "DROP TABLE" not in exc_info.value.message  # message doesn't echo back raw SQL text
    assert str(exc_info.value) == exc_info.value.message


# ---- Property tests (Hypothesis, R6 test plan) --------------------------------------------


@given(st.sampled_from(sorted(ALLOWED_TABLES)))
def test_accepted_statement_never_contains_a_second_statement(table: str) -> None:
    """No statement this validator accepts can smuggle in a second statement: feeding its own
    normalized output back through the validator must yield exactly one statement again."""
    sql = f"SELECT * FROM {table}"
    result = validate_sql(sql, allowed_tables=ALLOWED_TABLES, params={})
    # round-tripping the normalized SQL must still validate to the same single statement
    again = validate_sql(result.normalized_sql, allowed_tables=ALLOWED_TABLES, params={})
    assert again.referenced_tables == result.referenced_tables


_DENIED_NAMES = st.sampled_from(
    [
        "pg_sleep",
        "PG_SLEEP",
        "pg_read_file",
        "pg_ls_dir",
        "lo_import",
        "dblink",
        "pg_terminate_backend",
        "pg_advisory_lock",
        "set_config",
        "nextval",
        "setval",
        "currval",
        "txid_current",
    ]
)


@given(_DENIED_NAMES)
def test_denied_function_is_rejected_regardless_of_arguments(name: str) -> None:
    sql = f"SELECT {name}()"
    with pytest.raises(SqlRejected) as exc_info:
        validate_sql(sql, allowed_tables=ALLOWED_TABLES, params={})
    assert exc_info.value.code == FUNCTION_NOT_ALLOWED


@given(st.integers(min_value=1, max_value=5))
def test_nested_parentheses_within_limit_are_accepted(extra_parens: int) -> None:
    expr = "1"
    for _ in range(extra_parens):
        expr = f"({expr})"
    sql = f"SELECT {expr} FROM customer"
    validate_sql(sql, allowed_tables=ALLOWED_TABLES, params={})


def test_statement_over_the_nesting_depth_limit_is_rejected() -> None:
    expr = "1"
    for _ in range(MAX_NESTING_DEPTH * 2):
        expr = f"({expr} + 1)"
    sql = f"SELECT {expr} FROM customer"
    with pytest.raises(SqlRejected) as exc_info:
        validate_sql(sql, allowed_tables=ALLOWED_TABLES, params={})
    assert exc_info.value.code == "too_complex"


# `%` escaping: reproduces a real bug (found testing the knowledge-map pipeline end to end
# against a real database) where a `mod()` call, re-rendered by sqlglot's postgres dialect as the
# bare `%` operator, crashed every execution with psycopg's "incomplete placeholder: '%'" - every
# statement runs through `cur.execute(normalized_sql, params_dict)`, psycopg's pyformat style,
# which requires any literal `%` to be doubled.


def test_modulo_operator_is_escaped_for_psycopg_pyformat() -> None:
    validated = validate_sql(
        "SELECT 1 FROM customer WHERE mod(customer_id, 2) = 0",
        allowed_tables=ALLOWED_TABLES,
        params={},
    )
    assert "%%" in validated.normalized_sql
    assert "incomplete placeholder" not in (validated.normalized_sql % {})


def test_like_wildcard_is_escaped_for_psycopg_pyformat() -> None:
    validated = validate_sql(
        "SELECT 1 FROM customer WHERE email LIKE '%@example.com'",
        allowed_tables=ALLOWED_TABLES,
        params={},
    )
    assert "%%" in validated.normalized_sql
    assert "%@example.com" in (validated.normalized_sql % {})


def test_a_real_named_placeholder_still_substitutes_correctly() -> None:
    validated = validate_sql(
        "SELECT 1 FROM customer WHERE customer_id = :id AND mod(customer_id, 2) = 0",
        allowed_tables=ALLOWED_TABLES,
        params={"id": 1},
    )
    assert validated.normalized_sql % {"id": 42} == (
        "SELECT 1 FROM customer WHERE customer_id = 42 AND customer_id % 2 = 0"
    )
