"""Precision/recall/F1 with bootstrap confidence intervals (SPEC-020 R4, ADR-013).

Pure functions, no Postgres and no LLM gateway, so every workstream's variants can be scored
the same way regardless of what produced the predicted/actual sets. The resampling unit is
whatever the caller passes in `values` (a table, a column, a relationship, a rule) - never a
row - matching the plan's "split by database, not rows" principle.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Callable, Collection, Sequence

from pydantic import BaseModel

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def token_overlap_f1(predicted: str, reference: str) -> float:
    """Deterministic unigram token-overlap F1 (ROUGE-1-F-style) between two free-text strings:
    case-folded, naive alphanumeric tokenization, multiset overlap. WS3's payload-ablation default
    metric (`docs/research/handoff/WS3.md`) - a defensible, explainable proxy for "does the
    generated text cover the same content as the reference," with no claim of semantic judgment
    (unlike an LLM judge, which needs its own human-label validation first per Shankar et al.
    2024 - see `docs/research/papers/`)."""
    predicted_tokens = _TOKEN_RE.findall(predicted.lower())
    reference_tokens = _TOKEN_RE.findall(reference.lower())
    if not predicted_tokens and not reference_tokens:
        return 1.0
    if not predicted_tokens or not reference_tokens:
        return 0.0
    predicted_counts = Counter(predicted_tokens)
    reference_counts = Counter(reference_tokens)
    overlap = sum((predicted_counts & reference_counts).values())
    precision = overlap / len(predicted_tokens)
    recall = overlap / len(reference_tokens)
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


class MetricResult(BaseModel):
    precision: float
    recall: float
    f1: float
    true_positives: int
    false_positives: int
    false_negatives: int


class ConfidenceInterval(BaseModel):
    point_estimate: float
    low: float
    high: float
    n_resamples: int


def precision_recall_f1(predicted: Collection[object], actual: Collection[object]) -> MetricResult:
    """Precision/recall/F1 over two sets of identifiers (e.g. relationship keys, rule subject
    keys). Empty-denominator cases follow the usual scoring convention: a perfect score when
    both sides are empty (nothing to find, nothing claimed), and a defined 0/1 otherwise rather
    than a division error."""
    predicted_set = set(predicted)
    actual_set = set(actual)
    tp = len(predicted_set & actual_set)
    fp = len(predicted_set - actual_set)
    fn = len(actual_set - predicted_set)

    precision = 1.0 if not predicted_set else tp / len(predicted_set)
    recall = 1.0 if not actual_set else tp / len(actual_set)
    f1 = 0.0 if precision + recall == 0 else 2 * precision * recall / (precision + recall)
    if not predicted_set and not actual_set:
        f1 = 1.0

    return MetricResult(
        precision=precision,
        recall=recall,
        f1=f1,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
    )


def bootstrap_ci(
    values: Sequence[float],
    *,
    statistic: Callable[[Sequence[float]], float],
    n_resamples: int = 2000,
    alpha: float = 0.05,
    rng: random.Random | None = None,
) -> ConfidenceInterval:
    """Efron 1979 percentile bootstrap: resample `values` with replacement `n_resamples` times,
    recompute `statistic` each time, and read the (alpha/2, 1 - alpha/2) percentiles off the
    resulting distribution as the confidence interval. `values` must be the comparison unit
    (one entry per table/column/relationship/rule), not individual true/false labels pooled
    across units, so resampling does not mix units from different databases."""
    if not values:
        raise ValueError("bootstrap_ci requires at least one value")

    point_estimate = statistic(values)
    if len(values) == 1:
        return ConfidenceInterval(
            point_estimate=point_estimate, low=point_estimate, high=point_estimate, n_resamples=0
        )

    rng = rng or random.Random()
    n = len(values)
    resampled_stats = [
        statistic([values[rng.randrange(n)] for _ in range(n)]) for _ in range(n_resamples)
    ]
    resampled_stats.sort()
    low_idx = int((alpha / 2) * n_resamples)
    high_idx = min(int((1 - alpha / 2) * n_resamples), n_resamples - 1)

    return ConfidenceInterval(
        point_estimate=point_estimate,
        low=resampled_stats[low_idx],
        high=resampled_stats[high_idx],
        n_resamples=n_resamples,
    )


__all__ = [
    "MetricResult",
    "ConfidenceInterval",
    "precision_recall_f1",
    "bootstrap_ci",
    "token_overlap_f1",
]
