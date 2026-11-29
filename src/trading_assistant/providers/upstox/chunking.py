"""Split long historical-download ranges into Upstox-V3-safe request windows.

Upstox Historical Candle V3 limits one request to roughly one month for 1-15
minute candles and one quarter for hourly/long-minute candles, but intraday
data is available back to January 2022. Chunks are aligned to calendar
months/quarters so every completed chunk is immutable and can be cached; only
the chunk containing "today" ever needs to be re-downloaded.
"""
from __future__ import annotations

from datetime import date, timedelta

UPSTOX_INTRADAY_HISTORY_START = date(2022, 1, 1)


def _month_end(day: date) -> date:
    first_next = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return first_next - timedelta(days=1)


def _quarter_end(day: date) -> date:
    quarter_last_month = ((day.month - 1) // 3 + 1) * 3
    return _month_end(date(day.year, quarter_last_month, 1))


def max_chunk_kind(unit: str, interval: int) -> str | None:
    """'month', 'quarter' or None (single request allowed)."""
    unit = unit.strip().lower()
    if unit == "minutes":
        return "month" if interval <= 15 else "quarter"
    if unit == "hours":
        return "quarter"
    return None


def split_date_range(start: date, end: date, unit: str, interval: int) -> list[tuple[date, date]]:
    """Return inclusive (from, to) windows covering start..end in order."""
    if start > end:
        raise ValueError("start must be on or before end")
    kind = max_chunk_kind(unit, interval)
    if kind is None:
        return [(start, end)]
    boundary = _month_end if kind == "month" else _quarter_end
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        stop = min(boundary(cursor), end)
        windows.append((cursor, stop))
        cursor = stop + timedelta(days=1)
    return windows


def is_chunk_final(chunk_end: date, today: date) -> bool:
    """A chunk is immutable (cacheable) once it ended at least 2 days ago."""
    return chunk_end <= today - timedelta(days=2)
