from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from bisect import bisect_right
from math import isfinite
from typing import Sequence
from zoneinfo import ZoneInfo

from trading_assistant.features.indicators import (
    atr,
    ema,
    prior_rolling_extreme,
    relative_volume,
    rsi,
)
from trading_assistant.market.models import Candle


@dataclass(frozen=True, slots=True)
class CandleFeatures:
    symbol: str
    timeframe_seconds: int
    start_time: datetime
    close: float
    ema_9: float | None
    ema_20: float | None
    ema_50: float | None
    ema_200: float | None
    rsi_14: float | None
    atr_14: float | None
    atr_percent: float | None
    vwap: float | None
    relative_volume_20: float | None
    prior_high_20: float | None
    prior_low_20: float | None
    return_20: float | None
    relative_strength_20: float | None = None


def _session_date(candle: Candle, timezone_name: str) -> date:
    return candle.start_time.astimezone(ZoneInfo(timezone_name)).date()


def session_vwap(candles: Sequence[Candle], timezone_name: str = "Asia/Kolkata") -> tuple[float | None, ...]:
    """Cumulative typical-price VWAP, reset at each local exchange session."""
    zone = ZoneInfo(timezone_name)
    numerator = 0.0
    denominator = 0
    current_session: date | None = None
    result: list[float | None] = []
    for candle in candles:
        session = candle.start_time.astimezone(zone).date()
        if session != current_session:
            current_session = session
            numerator = 0.0
            denominator = 0
        volume = max(int(candle.volume), 0)
        typical_price = (candle.high + candle.low + candle.close) / 3.0
        numerator += typical_price * volume
        denominator += volume
        result.append(numerator / denominator if denominator else None)
    return tuple(result)


def compute_features(
    candles: Sequence[Candle],
    *,
    benchmark_candles: Sequence[Candle] | None = None,
    timezone_name: str = "Asia/Kolkata",
    relative_lookback: int = 20,
    breakout_lookback: int = 20,
) -> tuple[CandleFeatures, ...]:
    """Calculate causal features for chronological OHLCV candles.

    Inputs must be completed candles sorted oldest-to-newest. The function
    rejects duplicate/out-of-order timestamps and never uses future candles.
    Benchmark relative strength is aligned by exact candle start timestamp.
    """
    if not candles:
        return ()
    ordered = tuple(candles)
    for index, candle in enumerate(ordered):
        if candle.start_time.tzinfo is None or candle.start_time.utcoffset() is None:
            raise ValueError(f"candle timestamp at index {index} must be timezone-aware")
        if candle.end_time <= candle.start_time or candle.timeframe_seconds <= 0:
            raise ValueError(f"invalid candle interval at index {index}")
        if candle.low <= 0 or candle.high < max(candle.open, candle.close) or candle.low > min(candle.open, candle.close):
            raise ValueError(f"invalid OHLC range at index {index}")
        if any(not isfinite(float(value)) for value in (candle.open, candle.high, candle.low, candle.close)):
            raise ValueError(f"non-finite OHLC value at index {index}")
        if candle.volume < 0:
            raise ValueError(f"negative candle volume at index {index}")
        if index and candle.start_time <= ordered[index - 1].start_time:
            raise ValueError("candles must be strictly chronological with unique start times")

    closes = [float(item.close) for item in ordered]
    highs = [float(item.high) for item in ordered]
    lows = [float(item.low) for item in ordered]
    volumes = [float(item.volume) for item in ordered]

    ema9 = ema(closes, 9)
    ema20 = ema(closes, 20)
    ema50 = ema(closes, 50)
    ema200 = ema(closes, 200)
    rsi14 = rsi(closes, 14)
    atr14 = atr(highs, lows, closes, 14)
    vwap = session_vwap(ordered, timezone_name)
    relvol = relative_volume(volumes, relative_lookback)
    prior_high = prior_rolling_extreme(highs, breakout_lookback, highest=True)
    prior_low = prior_rolling_extreme(lows, breakout_lookback, highest=False)

    if benchmark_candles:
        benchmark = tuple(benchmark_candles)
        if any(benchmark[i].start_time <= benchmark[i - 1].start_time for i in range(1, len(benchmark))):
            raise ValueError("benchmark candles must be strictly chronological")
        if any(item.start_time.tzinfo is None or item.start_time.utcoffset() is None for item in benchmark):
            raise ValueError("benchmark timestamps must be timezone-aware")
        if any(item.close <= 0 or not isfinite(float(item.close)) for item in benchmark):
            raise ValueError("benchmark closes must be finite and positive")

    # As-of alignment: exact timestamp equality silently yields RS=None for every bar when
    # an index file is stamped differently from equity files (or misses one holiday), which
    # makes every downstream strategy that requires relative strength produce zero signals.
    benchmark_times = [item.start_time for item in benchmark_candles or ()]
    benchmark_closes = [float(item.close) for item in benchmark_candles or ()]

    def benchmark_close_asof(moment: datetime, max_gap_seconds: float) -> float | None:
        position = bisect_right(benchmark_times, moment) - 1
        if position < 0:
            return None
        if (moment - benchmark_times[position]).total_seconds() > max_gap_seconds:
            return None
        return benchmark_closes[position]

    features: list[CandleFeatures] = []
    for index, candle in enumerate(ordered):
        atr_value = atr14[index]
        atr_percent = (atr_value / candle.close * 100.0) if atr_value is not None and candle.close else None
        stock_return = None
        if index >= relative_lookback:
            base = closes[index - relative_lookback]
            if base > 0:
                stock_return = closes[index] / base - 1.0

        relative_strength = None
        if stock_return is not None and benchmark_candles:
            max_gap = 4.0 * candle.timeframe_seconds
            benchmark_now = benchmark_close_asof(candle.start_time, max_gap)
            benchmark_then = benchmark_close_asof(
                ordered[index - relative_lookback].start_time, max_gap
            )
            if benchmark_now is not None and benchmark_then and benchmark_then > 0:
                benchmark_return = benchmark_now / benchmark_then - 1.0
                relative_strength = stock_return - benchmark_return

        features.append(
            CandleFeatures(
                symbol=candle.symbol,
                timeframe_seconds=candle.timeframe_seconds,
                start_time=candle.start_time,
                close=candle.close,
                ema_9=ema9[index],
                ema_20=ema20[index],
                ema_50=ema50[index],
                ema_200=ema200[index],
                rsi_14=rsi14[index],
                atr_14=atr_value,
                atr_percent=atr_percent,
                vwap=vwap[index],
                relative_volume_20=relvol[index],
                prior_high_20=prior_high[index],
                prior_low_20=prior_low[index],
                return_20=stock_return,
                relative_strength_20=relative_strength,
            )
        )
    return tuple(features)
