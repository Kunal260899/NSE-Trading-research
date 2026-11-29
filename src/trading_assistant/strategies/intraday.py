from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, time

from trading_assistant.features import compute_features
from trading_assistant.market.models import Candle
from trading_assistant.strategies.common import INDIA_TZ, local_date, regime_as_of, safe_ratio_reward
from trading_assistant.strategies.models import TradeCandidate


def _intraday_score(
    *, trend: bool, momentum: float | None, above_vwap: bool,
    relative_volume: float | None, breakout: bool, avg_turnover: float,
    atr_percent: float | None,
    minimum_average_bar_turnover: float,
) -> tuple[float, tuple[str, ...]]:
    points = 0.0
    reasons: list[str] = []
    if trend:
        points += 20
        reasons.append("EMA 9 above EMA 20 and price above EMA 20")
    if momentum is not None and 50 <= momentum <= 70:
        points += 15 if 54 <= momentum <= 66 else 11
        reasons.append(f"RSI momentum {momentum:.1f}")
    if above_vwap:
        points += 15
        reasons.append("Price above session VWAP")
    if relative_volume is not None:
        if relative_volume >= 2.0:
            points += 20
        elif relative_volume >= 1.5:
            points += 16
        elif relative_volume >= 1.2:
            points += 10
        if relative_volume >= 1.5:
            reasons.append(f"Relative volume {relative_volume:.2f}x")
    if breakout:
        points += 15
        reasons.append("Close broke above prior 20-bar high")
    if avg_turnover >= minimum_average_bar_turnover * 5:
        liquidity_points = 10
    elif avg_turnover >= minimum_average_bar_turnover:
        liquidity_points = 7
    else:
        liquidity_points = 0
    if atr_percent is not None and 0.15 <= atr_percent <= 2.5:
        volatility_points = 5
    elif atr_percent is not None and 0.10 <= atr_percent <= 3.5:
        volatility_points = 3
    else:
        volatility_points = 0
    points += liquidity_points + volatility_points
    if liquidity_points:
        reasons.append(f"Average 5-minute turnover ₹{avg_turnover:,.0f}")
    return min(points, 100.0), tuple(reasons)


def generate_intraday_candidates(
    candles_5m_by_symbol: Mapping[str, Sequence[Candle]],
    candles_1m_by_symbol: Mapping[str, Sequence[Candle]],
    nifty50_daily: Sequence[Candle],
    nifty200_daily: Sequence[Candle],
    *,
    minimum_score: float = 70.0,
    minimum_reward_risk: float = 1.5,
    relative_volume_min: float = 1.5,
    minimum_average_bar_turnover: float = 1_000_000.0,
    entry_cutoff_time: time | None = None,
) -> tuple[TradeCandidate, ...]:
    """Create long momentum/breakout candidates with causal 1-minute confirmation.

    A 5-minute signal is known only at the signal candle close. The first
    eligible 1-minute candle after that time confirms strength; entry is the
    following 1-minute candle open, not the confirmation candle's past open.
    """
    result: list[TradeCandidate] = []
    for symbol, raw_5m in candles_5m_by_symbol.items():
        five = tuple(raw_5m)
        one = tuple(candles_1m_by_symbol.get(symbol, ()))
        if len(five) < 25 or len(one) < 3:
            continue
        features = compute_features(five)
        one_by_day: dict[object, list[int]] = {}
        for index, candle in enumerate(one):
            one_by_day.setdefault(local_date(candle.start_time), []).append(index)
        for i in range(20, len(five)):
            candle = five[i]
            feat = features[i]
            if any(value is None for value in (
                feat.ema_9, feat.ema_20, feat.rsi_14, feat.atr_14,
                feat.atr_percent, feat.vwap, feat.relative_volume_20,
                feat.prior_high_20,
            )):
                continue
            if i < 20:
                continue
            # Require an actual cross over the currently valid prior-window high.
            breakout = candle.close > float(feat.prior_high_20)
            previous_close = five[i - 1].close
            crossed = breakout and previous_close <= float(feat.prior_high_20)
            trend = bool(feat.ema_9 > feat.ema_20 and candle.close > feat.ema_20)
            momentum_ok = 50 <= float(feat.rsi_14) <= 70
            vwap_ok = candle.close > float(feat.vwap)
            volume_ok = float(feat.relative_volume_20) >= relative_volume_min
            avg_turnover = sum(
                five[j].close * five[j].volume for j in range(max(0, i - 20), i)
            ) / min(i, 20)
            score, reasons = _intraday_score(
                trend=trend, momentum=float(feat.rsi_14), above_vwap=vwap_ok,
                relative_volume=float(feat.relative_volume_20), breakout=crossed,
                avg_turnover=avg_turnover, atr_percent=feat.atr_percent,
                minimum_average_bar_turnover=minimum_average_bar_turnover,
            )
            if not (trend and momentum_ok and vwap_ok and volume_ok and crossed):
                continue
            regime = regime_as_of(
                candle.end_time, nifty50_daily, nifty200_daily, include_same_date=False
            )
            if not regime.allow_new_long_entries or avg_turnover < minimum_average_bar_turnover:
                continue
            day_indices = one_by_day.get(local_date(candle.end_time), [])
            confirmation_index: int | None = None
            entry_index: int | None = None
            for position, one_index in enumerate(day_indices):
                if one[one_index].start_time < candle.end_time:
                    continue
                confirm = one[one_index]
                if confirm.close > candle.close and confirm.close > confirm.open:
                    if position + 1 < len(day_indices):
                        confirmation_index = one_index
                        entry_index = day_indices[position + 1]
                    break
            if confirmation_index is None or entry_index is None:
                continue
            entry_bar = one[entry_index]
            if entry_cutoff_time is not None:
                local_entry_time = entry_bar.start_time.astimezone(INDIA_TZ).time().replace(tzinfo=None)
                if local_entry_time >= entry_cutoff_time:
                    continue
            entry = entry_bar.open
            prior_lows = [five[j].low for j in range(max(0, i - 4), i + 1)]
            structure_stop = min(prior_lows)
            atr_stop = entry - 1.5 * float(feat.atr_14)
            stop = max(structure_stop, atr_stop)
            if not 0 < stop < entry:
                continue
            target, rr = safe_ratio_reward(entry, stop, minimum_reward_risk)
            if score < minimum_score or rr < minimum_reward_risk:
                continue
            result.append(
                TradeCandidate(
                    strategy="intraday", symbol=symbol,
                    signal_time=candle.end_time,
                    confirmation_time=one[confirmation_index].end_time,
                    entry_time=entry_bar.start_time,
                    reference_price=entry, stop_price=stop, target_price=target,
                    score=score, risk_reward=rr, regime=regime.regime.value,
                    risk_multiplier=regime.risk_multiplier,
                    reasons=reasons + ("Confirmed by completed 1-minute candle",),
                    atr_value=float(feat.atr_14),
                    setup_variant="breakout_momentum",
                )
            )
    return tuple(result)
