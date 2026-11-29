"""R6: retry backoff timing (AC5: ~2s then ~4s then succeeds on attempt 3)."""

from core.engine.runner import backoff_seconds


def test_backoff_sequence_matches_r6() -> None:
    assert backoff_seconds(1) == 2
    assert backoff_seconds(2) == 4
    assert backoff_seconds(3) == 8


def test_backoff_caps_at_60_seconds() -> None:
    assert backoff_seconds(10) == 60
    assert backoff_seconds(100) == 60
