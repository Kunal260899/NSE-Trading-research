from datetime import date

from trading_assistant.providers.upstox.chunking import (
    is_chunk_final, split_date_range,
)


def test_minute_ranges_split_on_calendar_months_without_gaps():
    windows = split_date_range(date(2026, 1, 15), date(2026, 3, 10), "minutes", 5)
    assert windows == [
        (date(2026, 1, 15), date(2026, 1, 31)),
        (date(2026, 2, 1), date(2026, 2, 28)),
        (date(2026, 3, 1), date(2026, 3, 10)),
    ]


def test_hourly_ranges_split_on_calendar_quarters():
    windows = split_date_range(date(2025, 11, 20), date(2026, 5, 2), "hours", 1)
    assert windows == [
        (date(2025, 11, 20), date(2025, 12, 31)),
        (date(2026, 1, 1), date(2026, 3, 31)),
        (date(2026, 4, 1), date(2026, 5, 2)),
    ]


def test_daily_range_is_a_single_request_and_bad_range_rejected():
    assert split_date_range(date(2024, 1, 1), date(2026, 1, 1), "days", 1) == [
        (date(2024, 1, 1), date(2026, 1, 1))
    ]
    try:
        split_date_range(date(2026, 2, 1), date(2026, 1, 1), "minutes", 1)
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_chunk_finality_for_cache_reuse():
    assert is_chunk_final(date(2026, 10, 31), date(2026, 11, 24))
    assert not is_chunk_final(date(2026, 11, 24), date(2026, 11, 24))
