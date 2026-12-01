"""SPEC-014 R1/AC1/AC2: the pure, DB-independent pieces of cost aggregation -- range validation,
UTC period windows, and day zero-fill."""

from datetime import UTC, datetime, timedelta

import pytest

from core.observability.costs import (
    MAX_RANGE_DAYS,
    CostGroup,
    InvalidRange,
    _zero_fill_days,
    period_bounds,
    validate_range,
)


def test_validate_range_rejects_end_before_start() -> None:
    start = datetime(2026, 1, 2, tzinfo=UTC)
    end = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(InvalidRange):
        validate_range(start, end)


def test_validate_range_rejects_equal_bounds() -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(InvalidRange):
        validate_range(now, now)


def test_validate_range_rejects_over_max_days() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(days=MAX_RANGE_DAYS + 1)
    with pytest.raises(InvalidRange):
        validate_range(start, end)


def test_validate_range_accepts_max_days_exactly() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = start + timedelta(days=MAX_RANGE_DAYS)
    validate_range(start, end)  # must not raise


def test_period_bounds_today_is_midnight_to_now() -> None:
    now = datetime(2026, 6, 15, 14, 30, tzinfo=UTC)
    windows = period_bounds(now)
    today_start, today_end = windows["today"]
    assert today_start == datetime(2026, 6, 15, 0, 0, tzinfo=UTC)
    assert today_end == now


def test_period_bounds_month_to_date_starts_on_the_1st() -> None:
    now = datetime(2026, 6, 15, 14, 30, tzinfo=UTC)
    start, end = period_bounds(now)["month_to_date"]
    assert start == datetime(2026, 6, 1, tzinfo=UTC)
    assert end == now


def test_zero_fill_days_fills_every_day_in_range() -> None:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    end = datetime(2026, 1, 4, tzinfo=UTC)  # exclusive upper bound -> 3 days: 1, 2, 3
    existing = [
        CostGroup(
            key="2026-01-02",
            label="2026-01-02",
            usd=5.0,
            calls=2,
            tokens_in=10,
            tokens_out=5,
            cached_tokens=0,
            avg_latency_ms=100.0,
            error_rate=0.0,
        )
    ]
    filled = _zero_fill_days(existing, start, end)
    keys = [g.key for g in filled]
    assert keys == ["2026-01-01", "2026-01-02", "2026-01-03"]
    assert filled[0].usd == 0.0
    assert filled[0].calls == 0
    assert filled[1].usd == 5.0


def test_zero_fill_days_single_day_range() -> None:
    start = datetime(2026, 3, 1, tzinfo=UTC)
    end = datetime(2026, 3, 1, 23, 0, tzinfo=UTC)
    filled = _zero_fill_days([], start, end)
    assert [g.key for g in filled] == ["2026-03-01"]
