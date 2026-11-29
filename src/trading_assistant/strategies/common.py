from __future__ import annotations

from datetime import date, datetime
from typing import Sequence

from trading_assistant.features.market_regime import MarketRegimeSnapshot, classify_market_regime
from trading_assistant.market.models import Candle
from trading_assistant.market.timezones import INDIA_TZ


def local_date(value: datetime) -> date:
    return value.astimezone(INDIA_TZ).date()


def regime_as_of(
    timestamp: datetime,
    nifty50: Sequence[Candle],
    nifty200: Sequence[Candle],
    *,
    include_same_date: bool,
) -> MarketRegimeSnapshot:
    """Compute regime using only completed daily bars available at timestamp.

    Intraday callers set include_same_date=False because today's daily candle is
    not complete while the market is open. Daily swing callers may use the
    signal day's completed daily candles and set it to True.
    """
    cutoff = local_date(timestamp)
    def eligible(candles: Sequence[Candle]) -> tuple[Candle, ...]:
        if include_same_date:
            return tuple(c for c in candles if local_date(c.start_time) <= cutoff)
        return tuple(c for c in candles if local_date(c.start_time) < cutoff)

    return classify_market_regime(eligible(nifty50), eligible(nifty200))


def score_band(value: float | None, bands: Sequence[tuple[float, float]]) -> float:
    if value is None:
        return 0.0
    for threshold, score in bands:
        if value >= threshold:
            return score
    return 0.0


def safe_ratio_reward(entry: float, stop: float, target_multiple: float) -> tuple[float, float]:
    if not 0 < stop < entry or target_multiple <= 0:
        return 0.0, 0.0
    risk = entry - stop
    target = entry + risk * target_multiple
    # Return the requested multiple itself. Recomputing (target - entry) / risk suffers
    # float rounding (e.g. 1.4999999999999998) and made callers' `rr < minimum` checks
    # silently reject roughly a quarter of otherwise-valid signals at random.
    return target, target_multiple
