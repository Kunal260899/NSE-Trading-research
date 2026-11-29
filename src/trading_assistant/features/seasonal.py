"""Time-of-day aware intraday volume baselines.

The plain `relative_volume` indicator divides a bar's volume by the mean of the
previous N *bars*. On a continuous multi-session series, the opening bars of a
session (naturally 3-5x busier) are compared with the quiet late-session bars
of the previous day, so "2x relative volume" mostly means "it is 09:20".
This module compares a bar with the same clock-time bar on earlier sessions.
"""
from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from datetime import date, time
from zoneinfo import ZoneInfo

from trading_assistant.market.models import Candle

_IST = ZoneInfo("Asia/Kolkata")


def time_of_day_relative_volume(
    candles: Sequence[Candle], *, sessions: int = 10, min_sessions: int = 5,
) -> tuple[float | None, ...]:
    """Volume divided by the mean volume of the same clock slot on prior sessions.

    Strictly causal: only earlier sessions' same-slot bars are used. Returns
    None until `min_sessions` prior observations of that slot exist.
    """
    if sessions < 1 or not 1 <= min_sessions <= sessions:
        raise ValueError("require sessions >= 1 and 1 <= min_sessions <= sessions")
    history: dict[time, deque[tuple[date, float]]] = defaultdict(lambda: deque(maxlen=sessions))
    result: list[float | None] = []
    for candle in candles:
        local = candle.start_time.astimezone(_IST)
        slot, day = local.time(), local.date()
        prior = [volume for seen_day, volume in history[slot] if seen_day < day]
        if len(prior) >= min_sessions:
            baseline = sum(prior) / len(prior)
            result.append(float(candle.volume) / baseline if baseline > 0 else None)
        else:
            result.append(None)
        queue = history[slot]
        if queue and queue[-1][0] == day:
            queue[-1] = (day, float(candle.volume))
        else:
            queue.append((day, float(candle.volume)))
    return tuple(result)


def minutes_from_open(candle: Candle, open_time: time = time(9, 15)) -> float:
    local = candle.start_time.astimezone(_IST)
    return (local.hour * 60 + local.minute) - (open_time.hour * 60 + open_time.minute)
