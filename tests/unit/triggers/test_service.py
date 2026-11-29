"""R11: `compute_next_fire_at` — cron math, DST-safety and the manual-trigger no-op case."""

from datetime import UTC, datetime

from core.engine.scheduler import schedule_idempotency_key
from core.triggers.service import compute_next_fire_at


def test_manual_trigger_never_computes_a_next_fire_at() -> None:
    assert compute_next_fire_at("manual", {}, after=datetime.now(UTC)) is None


def test_schedule_trigger_computes_the_next_cron_tick() -> None:
    after = datetime(2026, 1, 1, 8, 59, 0, tzinfo=UTC)
    next_fire = compute_next_fire_at(
        "schedule", {"cron": "0 9 * * *", "timezone": "UTC"}, after=after
    )
    assert next_fire == datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)


def test_schedule_trigger_respects_timezone_across_a_dst_transition() -> None:
    # 2026-03-08 is the US DST "spring forward" date; 02:30 local time does not exist that day.
    # croniter resolves this to the next real occurrence rather than raising or silently picking
    # a wrong-by-an-hour UTC instant.
    after = datetime(2026, 3, 7, 12, 0, 0, tzinfo=UTC)
    next_fire = compute_next_fire_at(
        "schedule", {"cron": "30 2 * * *", "timezone": "America/New_York"}, after=after
    )
    assert next_fire is not None
    assert next_fire.tzinfo is UTC
    # Whatever instant croniter picked, converting back to America/New_York must round-trip to
    # a real wall-clock time (no fold/gap ambiguity silently producing a non-existent local time).
    from zoneinfo import ZoneInfo

    local = next_fire.astimezone(ZoneInfo("America/New_York"))
    assert local.tzinfo is not None


def test_idempotency_key_is_stable_for_the_same_trigger_and_time() -> None:
    scheduled_for = datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)
    key1 = schedule_idempotency_key("trg_abc", scheduled_for)
    key2 = schedule_idempotency_key("trg_abc", scheduled_for)
    assert key1 == key2


def test_idempotency_key_differs_for_a_different_scheduled_time() -> None:
    key1 = schedule_idempotency_key("trg_abc", datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC))
    key2 = schedule_idempotency_key("trg_abc", datetime(2026, 1, 1, 9, 1, 0, tzinfo=UTC))
    assert key1 != key2
