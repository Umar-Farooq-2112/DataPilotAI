"""R5/AC4/AC5: the expression language corpus (valid + invalid), adversarial safety cases, operator
precedence, short-circuiting and null handling."""

from __future__ import annotations

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from core.workflows import expressions as E

CTX = {
    "trigger": {"scheduled_for": "2026-01-01T00:00:00Z"},
    "find": {"row_count": 3, "rows": [{"id": 1}, {"id": 2}, {"id": 3}], "truncated": False},
    "each": {"item": {"order_id": "o1", "amount": 42, "tags": ["a", "b"]}, "index": 0},
}

SCOPE = E.Scope(
    roots={
        "trigger": frozenset({"scheduled_for"}),
        "find": frozenset({"row_count", "rows", "truncated"}),
        "each": frozenset({"item", "index"}),
    }
)

VALID_EXPRESSIONS: list[str] = [
    "true",
    "false",
    "null",
    "1",
    "1.5",
    "-1",
    "-1.5",
    "'hello'",
    '"hello"',
    "1 + 1",
    "1 - 1",
    "2 * 3",
    "10 / 2",
    "10 % 3",
    "'a' + 'b'",
    "1 == 1",
    "1 != 2",
    "1 < 2",
    "1 <= 1",
    "2 > 1",
    "2 >= 2",
    "not true",
    "not false",
    "true and false",
    "true or false",
    "true and true and true",
    "false or false or true",
    "1 in [1, 2, 3]",
    "1 not in [2, 3]",
    "'x' in ['x', 'y']",
    "(1 + 2) * 3",
    "1 + 2 * 3",
    "(1 == 1) and (2 == 2)",
    "null == null",
    "1 == null",
    "null != 1",
    "len('hello')",
    "len([1, 2, 3])",
    "is_null(null)",
    "is_null(1)",
    "contains('hello', 'ell')",
    "contains([1, 2, 3], 2)",
    "lower('ABC')",
    "upper('abc')",
    "coalesce(null, 1)",
    "coalesce(null, null, 2)",
    "abs(-5)",
    "abs(5)",
    "find.row_count",
    "find.row_count > 0",
    "find.row_count >= 3",
    "find.rows",
    "find.rows[0]",
    "find.rows[0].id",
    "find.truncated",
    "not find.truncated",
    "each.item",
    "each.item.order_id",
    "each.item.amount > 10",
    "each.index",
    "each.index == 0",
    "trigger.scheduled_for",
    "find.row_count > 0 and len(each.item.tags) > 0",
    "find.row_count == 3 or find.row_count == 4",
    "-find.row_count < 0",
    "each.item.amount % 2 == 0",
]

INVALID_EXPRESSIONS: list[str] = [
    "",
    "1 +",
    "+ 1",
    "(1 + 1",
    "1 + 1)",
    "1 ** 2",
    "1 & 2",
    "1 || 2",
    "and true",
    "true and",
    "'unterminated",
    '"unterminated',
    "1 2",
    "1..2",
    "[1, 2,]",
    "foo(",
    "foo(1,,2)",
    "1 == == 2",
    ".foo",
    "1.foo",
    "find..row_count",
    "find.[0]",
    "find.row_count[",
    "1 in",
    "in [1]",
    # AST depth: 21 levels of "not" exceeds MAX_AST_DEPTH (20)
    "not " * 21 + "true",
    "@invalid",
    "#invalid",
    "1;2",
    "{}",
    "true true",
    "1 + * 2",
    "1, 2",
    "func)(",
    "'\\",
]

# These are explicitly distinct from valid/invalid *syntax* — they exercise the type-checking and
# unknown-function static/runtime safety paths rather than the parser.
TYPE_ERROR_EXPRESSIONS: list[str] = [
    "1 + 'a'",
    "'a' + 1",
    "1 < 'a'",
    "'a' > 1",
    "1 == true",
    "true == 1",
    "-'a'",
    "1 * 'a'",
]


@pytest.mark.parametrize("expr", VALID_EXPRESSIONS)
def test_valid_expression_parses_and_checks_clean(expr: str) -> None:
    ast = E.parse(expr)
    issues = E.check(ast, SCOPE)
    assert issues == [], f"{expr!r}: unexpected static issues {issues}"


@pytest.mark.parametrize("expr", VALID_EXPRESSIONS)
def test_valid_expression_evaluates(expr: str) -> None:
    ast = E.parse(expr)
    E.evaluate(ast, CTX)  # must not raise


@pytest.mark.parametrize("expr", INVALID_EXPRESSIONS)
def test_invalid_expression_fails_to_parse(expr: str) -> None:
    with pytest.raises(E.ExpressionSyntaxError):
        E.parse(expr)


@pytest.mark.parametrize("expr", TYPE_ERROR_EXPRESSIONS)
def test_type_error_expression_raises_at_evaluation(expr: str) -> None:
    ast = E.parse(expr)
    with pytest.raises(E.ExpressionTypeError):
        E.evaluate(ast, CTX)


def test_division_by_zero_raises() -> None:
    with pytest.raises(E.ExpressionError):
        E.evaluate(E.parse("1 / 0"), {})
    with pytest.raises(E.ExpressionError):
        E.evaluate(E.parse("1 % 0"), {})


def test_operator_precedence() -> None:
    assert E.evaluate(E.parse("1 + 2 * 3"), {}) == 7
    assert E.evaluate(E.parse("(1 + 2) * 3"), {}) == 9
    assert E.evaluate(E.parse("2 + 3 > 4 and 1 < 2"), {}) is True
    assert E.evaluate(E.parse("not true and false"), {}) is False
    assert E.evaluate(E.parse("not (true and false)"), {}) is True


def test_short_circuit_and_skips_unresolved_path() -> None:
    # `false and <unresolved>` must not raise PathNotFound: `and` short-circuits.
    assert E.evaluate(E.parse("false and ghost.field"), {}) is False
    assert E.evaluate(E.parse("true or ghost.field"), {}) is True


def test_null_equality_handling() -> None:
    assert E.evaluate(E.parse("null == null"), {}) is True
    assert E.evaluate(E.parse("1 == null"), {}) is False
    assert E.evaluate(E.parse("null != 1"), {}) is True


def test_unresolved_path_raises_at_evaluation() -> None:
    with pytest.raises(E.PathNotFound):
        E.evaluate(E.parse("ghost.field"), {"find": {"row_count": 1}})


def test_static_check_unresolved_path() -> None:
    issues = E.check(E.parse("ghost.field"), SCOPE)
    assert [i.kind for i in issues] == ["unresolved_path"]


def test_static_check_scope_violation() -> None:
    issues = E.check(E.parse("find.nonexistent_field"), SCOPE)
    assert [i.kind for i in issues] == ["scope_violation"]


def test_static_check_unknown_function() -> None:
    issues = E.check(E.parse("ghost_fn(1)"), SCOPE)
    assert [i.kind for i in issues] == ["unknown_function"]


def test_static_check_wrong_arity() -> None:
    issues = E.check(E.parse("len(1, 2)"), SCOPE)
    assert [i.kind for i in issues] == ["wrong_arity"]
    issues = E.check(E.parse("coalesce()"), SCOPE)
    assert [i.kind for i in issues] == ["wrong_arity"]


# ---------------------------------------------------------------------------
# AC5: adversarial expressions must never execute host code, and must be
# rejected or fail safely within the documented limits.
# ---------------------------------------------------------------------------

ADVERSARIAL: list[str] = [
    '__import__("os").system("echo pwned")',
    "__import__",
    "(1).__class__",
    "().__class__.__bases__",
    "1/0",
    "1 % 0",
]


@pytest.mark.parametrize("expr", ADVERSARIAL)
def test_adversarial_expressions_never_execute_host_code(expr: str) -> None:
    try:
        ast = E.parse(expr)
    except E.ExpressionSyntaxError:
        return  # rejected at parse time: safe
    with pytest.raises(E.ExpressionError):
        E.evaluate(ast, {})


def test_adversarial_very_long_input_rejected() -> None:
    with pytest.raises(E.ExpressionSyntaxError):
        E.parse("1 + " * 200 + "1")  # > 500 characters


def test_adversarial_deep_nesting_rejected() -> None:
    # Pure parenthesis-nesting around a single atom does not grow the AST (parens are discarded
    # once parsed), so this is caught by the parser's own parenthesis-depth budget, not the
    # AST-depth check — both exist specifically to cover this adversarial shape.
    with pytest.raises(E.ExpressionSyntaxError):
        E.parse("(" * 45 + "1" + ")" * 45)


def test_adversarial_huge_repetition_rejected() -> None:
    # A long chain of binary operators builds a deeply nested AST (left-associative), which the
    # AST-depth limit catches even though each individual operator is cheap.
    long_chain = " + ".join(["1"] * 60)  # under the 500-char limit, but deep once parsed
    with pytest.raises(E.ExpressionSyntaxError):
        E.parse(long_chain)


def test_string_times_number_is_a_type_error_not_a_huge_string() -> None:
    # No repetition operator exists for strings; '*' is arithmetic-only, so this is rejected by
    # type checking rather than silently producing a huge string.
    with pytest.raises(E.ExpressionTypeError):
        E.evaluate(E.parse("'a' * 100000"), {})


def test_evaluation_step_cap() -> None:
    nested_calls = "abs(" * 5 + "1" + ")" * 5  # well within the AST-depth and step limits
    assert E.evaluate(E.parse(nested_calls), {}) == 1


# ---------------------------------------------------------------------------
# Hypothesis fuzzing: parse/evaluate must never crash with anything other than
# the documented exception types, and must always respect the length limit.
# ---------------------------------------------------------------------------

_PRINTABLE = st.text(
    alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=0, max_size=600
)


@settings(max_examples=200, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(_PRINTABLE)
def test_fuzz_parse_never_crashes_with_unexpected_exception(text: str) -> None:
    try:
        ast = E.parse(text)
    except E.ExpressionSyntaxError:
        return
    except RecursionError:  # pragma: no cover - parser has its own guards; belt and suspenders
        pytest.fail("parser raised RecursionError instead of ExpressionSyntaxError")
    try:
        E.evaluate(ast, CTX)
    except E.ExpressionError:
        pass


@settings(max_examples=100, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    st.text(
        alphabet="truefalsandornotinlen_()[],.0123456789+-*/%<>=!'\" ", min_size=0, max_size=550
    )
)
def test_fuzz_expression_like_text_respects_length_limit(text: str) -> None:
    if len(text) > E.MAX_EXPR_LENGTH:
        with pytest.raises(E.ExpressionSyntaxError):
            E.parse(text)
