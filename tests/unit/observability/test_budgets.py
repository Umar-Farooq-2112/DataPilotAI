"""SPEC-014 R2/AC5: the pure period math the evaluator's "once per period per threshold" guarantee
relies on. The evaluator itself (DB writes, notification idempotency) is covered by an integration
test (testcontainers; see tests/integration) since it needs a real `cost_entries`/`budgets` table.
"""

from datetime import UTC, datetime

from core.observability.budgets import RealClock, period_key, period_start


def test_period_start_day_is_midnight_utc() -> None:
    now = datetime(2026, 6, 15, 14, 30, 1, tzinfo=UTC)
    assert period_start("day", now=now) == datetime(2026, 6, 15, tzinfo=UTC)


def test_period_start_month_is_first_of_month() -> None:
    now = datetime(2026, 6, 15, 14, 30, 1, tzinfo=UTC)
    assert period_start("month", now=now) == datetime(2026, 6, 1, tzinfo=UTC)


def test_period_key_day_is_isoformat_date() -> None:
    now = datetime(2026, 6, 15, 14, 30, tzinfo=UTC)
    assert period_key("day", now=now) == "2026-06-15"


def test_period_key_month_is_year_month() -> None:
    now = datetime(2026, 6, 15, 14, 30, tzinfo=UTC)
    assert period_key("month", now=now) == "2026-06"


def test_period_key_changes_at_midnight_but_not_within_a_day() -> None:
    """AC5's "exactly once each ... and again the next day": the idempotency key this evaluator
    builds (`f"{kind}:{budget_id}:{period_key(...)}"`) must stay the same across ticks on the same
    day and change the next day."""
    morning = datetime(2026, 6, 15, 0, 0, 1, tzinfo=UTC)
    evening = datetime(2026, 6, 15, 23, 59, 59, tzinfo=UTC)
    next_day = datetime(2026, 6, 16, 0, 0, 1, tzinfo=UTC)
    assert period_key("day", now=morning) == period_key("day", now=evening)
    assert period_key("day", now=morning) != period_key("day", now=next_day)


def test_real_clock_returns_aware_utc_now() -> None:
    now = RealClock().now()
    assert now.tzinfo is not None
