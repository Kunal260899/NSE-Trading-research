from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Sequence

from trading_assistant.features.indicators import ema
from trading_assistant.market.models import Candle


class Regime(StrEnum):
    BULLISH = "bullish"
    NEUTRAL = "neutral"
    BEARISH = "bearish"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class BenchmarkRegime:
    symbol: str
    regime: Regime
    close: float | None
    ema_20: float | None
    ema_50: float | None


@dataclass(frozen=True, slots=True)
class MarketRegimeSnapshot:
    regime: Regime
    nifty50: BenchmarkRegime
    nifty200: BenchmarkRegime
    allow_new_long_entries: bool
    risk_multiplier: float
    reason: str


def _benchmark_regime(symbol: str, candles: Sequence[Candle]) -> BenchmarkRegime:
    if len(candles) < 50:
        return BenchmarkRegime(symbol, Regime.UNKNOWN, None, None, None)
    for index, candle in enumerate(candles):
        if candle.start_time.tzinfo is None or candle.start_time.utcoffset() is None:
            raise ValueError(f"{symbol} candle timestamps must be timezone-aware")
        if index and candle.start_time <= candles[index - 1].start_time:
            raise ValueError(f"{symbol} candles must be strictly chronological")
    closes = [float(item.close) for item in candles]
    ema20 = ema(closes, 20)[-1]
    ema50 = ema(closes, 50)[-1]
    close = closes[-1]
    if ema20 is None or ema50 is None:
        regime = Regime.UNKNOWN
    elif close > ema20 > ema50:
        regime = Regime.BULLISH
    elif close < ema20 < ema50:
        regime = Regime.BEARISH
    else:
        regime = Regime.NEUTRAL
    return BenchmarkRegime(symbol, regime, close, ema20, ema50)


def classify_market_regime(
    nifty50_candles: Sequence[Candle], nifty200_candles: Sequence[Candle]
) -> MarketRegimeSnapshot:
    """Combine daily Nifty 50 and Nifty 200 trends into a long-side filter.

    Both bullish => bullish/full risk. Either bearish => bearish/no new longs.
    Mixed/sideways => neutral/half risk. Missing warm-up data => fail closed.
    """
    nifty50 = _benchmark_regime("NIFTY50", nifty50_candles)
    nifty200 = _benchmark_regime("NIFTY200", nifty200_candles)
    if Regime.UNKNOWN in {nifty50.regime, nifty200.regime}:
        return MarketRegimeSnapshot(
            Regime.UNKNOWN, nifty50, nifty200, False, 0.0,
            "Insufficient benchmark history; new long entries are blocked.",
        )
    if Regime.BEARISH in {nifty50.regime, nifty200.regime}:
        return MarketRegimeSnapshot(
            Regime.BEARISH, nifty50, nifty200, False, 0.0,
            "At least one benchmark is bearish; new long entries are blocked.",
        )
    if nifty50.regime == nifty200.regime == Regime.BULLISH:
        return MarketRegimeSnapshot(
            Regime.BULLISH, nifty50, nifty200, True, 1.0,
            "Both benchmarks are bullish; normal research risk limits apply.",
        )
    return MarketRegimeSnapshot(
        Regime.NEUTRAL, nifty50, nifty200, True, 0.5,
        "Benchmarks are mixed or sideways; use half the normal risk budget.",
    )
