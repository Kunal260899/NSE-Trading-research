"""Synthetic NSE-like market data for pipeline tests and negative-control runs.

By default (`trend_persistence=0`) minute returns are i.i.d., so there is NO
exploitable edge by construction: a sound research/walk-forward process must not
report a robust edge on it (negative control). With `trend_persistence` near 1 the
return drift persists for many minutes (momentum), which *does* contain a
trend-following edge: use it as a positive control to prove the machinery can see
an edge when one exists. Neither says anything about real-market profitability.
"""
from __future__ import annotations

import math
import random
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from trading_assistant.market.models import Candle

IST = ZoneInfo("Asia/Kolkata")


def trading_days(start: date, count: int) -> list[date]:
    days, cursor = [], start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _utc(day: date, minute_of_session: int) -> datetime:
    local = datetime.combine(day, time(9, 15), tzinfo=IST) + timedelta(minutes=minute_of_session)
    return local.astimezone(timezone.utc)


def resample(candles: Sequence[Candle], seconds: int, symbol: str | None = None) -> list[Candle]:
    buckets: dict[datetime, list[Candle]] = {}
    for c in candles:
        epoch = int(c.start_time.timestamp() // seconds) * seconds
        # Align hourly buckets to the 09:15 IST open (03:45 UTC) like the exchange feed.
        if seconds == 3600:
            epoch = int((c.start_time.timestamp() - 2700) // 3600) * 3600 + 2700
        buckets.setdefault(datetime.fromtimestamp(epoch, tz=timezone.utc), []).append(c)
    out = []
    for start in sorted(buckets):
        rows = sorted(buckets[start], key=lambda c: c.start_time)
        out.append(Candle(
            symbol or rows[0].symbol, rows[0].exchange, seconds, start,
            start + timedelta(seconds=seconds), rows[0].open, max(r.high for r in rows),
            min(r.low for r in rows), rows[-1].close, sum(r.volume for r in rows),
            sum(r.tick_count for r in rows), "synthetic",
        ))
    return out


def make_symbol_minutes(
    symbol: str, days: Sequence[date], rng: random.Random, *, start_price: float = 400.0,
    minute_vol: float = 0.0007, base_volume: int = 6000,
    trend_persistence: float = 0.0,
) -> list[Candle]:
    price, drift, out = start_price, 0.0, []
    for day in days:
        price *= math.exp(rng.gauss(0, 0.004))  # overnight gap
        for minute in range(375):
            drift = trend_persistence * drift + rng.gauss(0, 0.00004)
            ret = drift + rng.gauss(0, minute_vol)
            open_ = price
            close = price * math.exp(ret)
            high = max(open_, close) * (1 + abs(rng.gauss(0, 0.0002)))
            low = min(open_, close) * (1 - abs(rng.gauss(0, 0.0002)))
            u_shape = 1.0 + 2.5 * math.exp(-minute / 20) + 1.2 * math.exp(-(374 - minute) / 25)
            volume = int(base_volume * u_shape * rng.lognormvariate(0, 0.6))
            start = _utc(day, minute)
            out.append(Candle(symbol, "NSE", 60, start, start + timedelta(minutes=1),
                              open_, high, low, close, volume, 0, "synthetic"))
            price = close
    return out


def make_daily(symbol: str, days: Sequence[date], rng: random.Random, start_price: float,
               drift: float = 0.0004, vol: float = 0.012, volume: int = 2_000_000) -> list[Candle]:
    price, out = start_price, []
    for day in days:
        close = price * math.exp(drift + rng.gauss(0, vol))
        high = max(price, close) * (1 + abs(rng.gauss(0, 0.004)))
        low = min(price, close) * (1 - abs(rng.gauss(0, 0.004)))
        start = datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(timezone.utc)
        out.append(Candle(symbol, "NSE", 86400, start, start + timedelta(days=1), price, high, low,
                          close, int(volume * rng.lognormvariate(0, 0.3)), 0, "synthetic"))
        price = close
    return out


def make_market(
    symbols: Sequence[str], *, sessions: int = 20, history_days: int = 260, seed: int = 1,
    first_session: date = date(2026, 3, 2), trend_persistence: float = 0.0,
) -> dict:
    """Return dict(daily, hourly, five, one, nifty50, nifty200, nifty200_5m, session_days)."""
    rng = random.Random(seed)
    window = trading_days(first_session, sessions)
    history = trading_days(first_session - timedelta(days=int(history_days * 1.5)), history_days)
    history = [d for d in history if d < first_session][-history_days:]
    nifty50 = make_daily("NIFTY50", history + window, rng, 22000, drift=0.0006, vol=0.006)
    nifty200 = make_daily("NIFTY200", history + window, rng, 12000, drift=0.0006, vol=0.006)
    daily, hourly, five, one = {}, {}, {}, {}
    for symbol in symbols:
        start_price = rng.uniform(80, 900)
        minutes = make_symbol_minutes(symbol, window, rng, start_price=start_price,
                                      trend_persistence=trend_persistence)
        one[symbol] = minutes
        five[symbol] = resample(minutes, 300)
        hourly[symbol] = resample(minutes, 3600)
        hist = make_daily(symbol, history, rng, start_price * 0.9)
        in_window = []
        for day in window:
            rows = [m for m in minutes if m.start_time.astimezone(IST).date() == day]
            start = datetime.combine(day, time(0, 0), tzinfo=IST).astimezone(timezone.utc)
            in_window.append(Candle(symbol, "NSE", 86400, start, start + timedelta(days=1),
                                    rows[0].open, max(r.high for r in rows), min(r.low for r in rows),
                                    rows[-1].close, sum(r.volume for r in rows), 0, "synthetic"))
        daily[symbol] = hist + in_window
    index_minutes = make_symbol_minutes("NIFTY200", window, rng, start_price=12000, minute_vol=0.0002,
                                        base_volume=1_000_000)
    return {
        "daily": daily, "hourly": hourly, "five": five, "one": one,
        "nifty50": nifty50, "nifty200": nifty200,
        "nifty200_5m": resample(index_minutes, 300), "session_days": window,
    }
