"""Unit tests for tools/kb_eval/metrics.py (SPEC-020 R4/AC4): pure, no Postgres, no LLM gateway."""

import random

import pytest

from tools.kb_eval.metrics import bootstrap_ci, precision_recall_f1, token_overlap_f1


def test_precision_recall_f1_basic() -> None:
    # 16 true positives, 4 false positives (predicted but not actual), 4 false negatives
    # (actual but not predicted) -> precision = 16/20 = 0.8, recall = 16/20 = 0.8.
    predicted = {f"p{i}" for i in range(16)} | {f"fp{i}" for i in range(4)}
    actual = {f"p{i}" for i in range(16)} | {f"fn{i}" for i in range(4)}

    result = precision_recall_f1(predicted, actual)

    assert result.precision == 0.8
    assert result.recall == 0.8
    assert result.f1 == pytest.approx(0.8)
    assert result.true_positives == 16
    assert result.false_positives == 4
    assert result.false_negatives == 4


def test_precision_recall_f1_empty_actual_and_predicted() -> None:
    result = precision_recall_f1(set(), set())
    assert result.precision == 1.0
    assert result.recall == 1.0
    assert result.f1 == 1.0


def test_precision_recall_f1_no_predictions() -> None:
    result = precision_recall_f1(set(), {"a", "b"})
    assert result.precision == 1.0
    assert result.recall == 0.0
    assert result.f1 == 0.0


def test_precision_recall_f1_no_overlap() -> None:
    result = precision_recall_f1({"x"}, {"y"})
    assert result.precision == 0.0
    assert result.recall == 0.0
    assert result.f1 == 0.0


def test_bootstrap_ci_contains_known_mean() -> None:
    rng = random.Random(1234)
    values = [1.0] * 8 + [0.0] * 2  # mean = 0.8

    ci = bootstrap_ci(values, statistic=lambda xs: sum(xs) / len(xs), n_resamples=2000, rng=rng)

    assert ci.point_estimate == 0.8
    assert ci.low <= 0.8 <= ci.high
    assert ci.low <= ci.high


def test_bootstrap_ci_single_value_is_degenerate() -> None:
    ci = bootstrap_ci([0.8], statistic=lambda xs: sum(xs) / len(xs), rng=random.Random(1))
    assert ci.point_estimate == 0.8
    assert ci.low == 0.8
    assert ci.high == 0.8


def test_bootstrap_ci_rejects_empty_values() -> None:
    with pytest.raises(ValueError):
        bootstrap_ci([], statistic=lambda xs: 0.0)


def test_token_overlap_f1_identical_text_is_one() -> None:
    text = "the unique identifier of the hero"
    assert token_overlap_f1(text, text) == 1.0


def test_token_overlap_f1_disjoint_text_is_zero() -> None:
    assert (
        token_overlap_f1("completely unrelated words here", "totally different content indeed")
        == 0.0
    )


def test_token_overlap_f1_partial_overlap_is_between_zero_and_one() -> None:
    score = token_overlap_f1("the id of the superhero's gender", "the gender id of the superhero")
    assert 0.0 < score < 1.0


def test_token_overlap_f1_both_empty_is_one() -> None:
    assert token_overlap_f1("", "") == 1.0


def test_token_overlap_f1_one_empty_is_zero() -> None:
    assert token_overlap_f1("something", "") == 0.0
    assert token_overlap_f1("", "something") == 0.0
