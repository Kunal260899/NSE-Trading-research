from datetime import datetime, timedelta, timezone

from trading_assistant.features.seasonal import minutes_from_open, time_of_day_relative_volume
from trading_assistant.market.models import Candle


def _bar(day_offset, slot_minutes, volume):
    start = datetime(2026, 11, 2, 3, 45, tzinfo=timezone.utc) + timedelta(
        days=day_offset, minutes=slot_minutes)
    return Candle("ABC", "NSE", 300, start, start + timedelta(minutes=5),
                  100, 101, 99, 100, volume, 0, "test")


def test_same_slot_baseline_ignores_other_times_of_day_and_is_causal():
    bars = []
    for day in range(6):
        bars.append(_bar(day, 0, 1000))   # busy opening bar every day
        bars.append(_bar(day, 60, 100))   # quiet mid-session bar
    bars.append(_bar(6, 0, 2000))         # opening bar twice the usual open
    bars.append(_bar(6, 60, 200))         # mid bar twice the usual mid
    rel = time_of_day_relative_volume(bars, sessions=10, min_sessions=5)
    assert rel[0] is None and rel[1] is None
    assert abs(rel[-2] - 2.0) < 1e-9 and abs(rel[-1] - 2.0) < 1e-9


def test_minutes_from_open():
    assert minutes_from_open(_bar(0, 0, 1)) == 0
    assert minutes_from_open(_bar(0, 45, 1)) == 45
