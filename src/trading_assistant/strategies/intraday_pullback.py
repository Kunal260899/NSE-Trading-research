from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from datetime import time

from trading_assistant.features import compute_features
from trading_assistant.features.seasonal import minutes_from_open, time_of_day_relative_volume
from trading_assistant.market.models import Candle
from trading_assistant.strategies.common import (
    INDIA_TZ,
    local_date,
    regime_as_of,
    safe_ratio_reward,
)
from trading_assistant.strategies.models import TradeCandidate


@dataclass(frozen=True, slots=True)
class PullbackParams:
    """Every tunable pullback rule in one place. Defaults reproduce the original strategy."""

    lookback_bars: int = 4
    max_depth_atr: float = 0.75            # lowest allowed pullback low below EMA20
    max_above_zone_atr: float = 0.25       # pullback low may sit this far above EMA9/20 zone
    ema50_rising_bars: int = 3
    max_extension_ema20_atr: float = 2.0
    min_recovery_close_above_prior_high_atr: float = 0.0
    rsi_min: float = 50.0
    rsi_max: float = 75.0
    rel_volume_min: float = 2.0
    rel_volume_max: float | None = None    # diagnostics showed 3x-5x may be worse than 2x-3x
    tod_rel_volume_min: float | None = None  # same-clock-slot volume ratio (opt-in)
    min_turnover: float = 1_000_000.0
    atr_pct_min: float = 0.10
    atr_pct_max: float = 3.5
    min_score: float = 70.0
    min_reward_risk: float = 1.5
    stop_atr_multiple: float = 1.25
    structure_buffer_atr: float = 0.10
    confirmation_window_minutes: int = 3
    cooldown_bars: int = 4
    earliest_entry: time | None = None     # IST, e.g. time(9, 45) to skip the opening noise
    entry_cutoff: time | None = None
    allowed_regimes: tuple[str, ...] = ("bullish", "neutral")
    # Cost realism: round-trip cost expressed in units of risk (R) = cost_bps / stop_distance_bps.
    # A 0.4% stop with 0.3% round-trip cost burns 0.75R before the trade even moves.
    assumed_round_trip_cost_bps: float = 30.0
    max_cost_r: float | None = None

    def __post_init__(self) -> None:
        if self.lookback_bars < 1 or self.confirmation_window_minutes < 1:
            raise ValueError("lookback_bars and confirmation_window_minutes must be positive")
        if self.rel_volume_min <= 0 or self.min_reward_risk <= 0:
            raise ValueError("relative volume and reward/risk thresholds must be positive")
        if self.rel_volume_max is not None and self.rel_volume_max <= self.rel_volume_min:
            raise ValueError("rel_volume_max must exceed rel_volume_min")
        if self.rsi_min >= self.rsi_max:
            raise ValueError("rsi_min must be below rsi_max")
        if self.stop_atr_multiple <= 0 or self.max_depth_atr <= 0:
            raise ValueError("ATR multiples must be positive")


def prepare_symbol_features(five: Sequence[Candle]):
    """Per-symbol indicator arrays; reusable across parameter sets (they are parameter-free)."""
    return compute_features(five), time_of_day_relative_volume(five)


def _recent_controlled_pullback(
    candles: Sequence[Candle], features, signal_index: int, *, lookback_bars: int = 4,
    max_depth_atr: float = 0.75, max_above_zone_atr: float = 0.25,
) -> tuple[int, float] | None:
    """Return (bar index, pullback low) for a recent touch of the EMA zone.

    Only bars before the recovery/signal bar are examined. The low must reach
    the EMA9/EMA20 area without materially breaking the medium-term EMA50.
    """
    start = max(0, signal_index - lookback_bars)
    touches: list[tuple[int, float]] = []
    for index in range(start, signal_index):
        feat = features[index]
        if feat.ema_9 is None or feat.ema_20 is None or feat.ema_50 is None or feat.atr_14 is None:
            continue
        fast_zone = max(float(feat.ema_9), float(feat.ema_20))
        slow_floor = float(feat.ema_20) - max_depth_atr * float(feat.atr_14)
        upper = fast_zone + max_above_zone_atr * float(feat.atr_14)
        candle = candles[index]
        touched_zone = candle.low <= upper and candle.low >= slow_floor
        held_medium_trend = candle.close >= float(feat.ema_50)
        if touched_zone and held_medium_trend:
            touches.append((index, float(candle.low)))
    if not touches:
        return None
    # The lowest of the qualifying pullback bars defines structural support.
    return min(touches, key=lambda item: item[1])


def _pullback_score(
    *,
    trend: bool,
    pullback_distance_atr: float,
    rsi_value: float,
    above_vwap: bool,
    relative_volume_value: float,
    recovery_extension_atr: float,
    average_turnover: float,
    minimum_average_bar_turnover: float,
    atr_percent: float,
) -> tuple[float, tuple[str, ...]]:
    """Score setup quality while avoiding a saturated 100 for every valid signal."""
    score = 0.0
    reasons: list[str] = []
    if trend:
        score += 20
        reasons.append("Bullish EMA9 > EMA20 > EMA50 alignment; EMA50 rising")
    if pullback_distance_atr <= 0.75:
        score += 20
        reasons.append("Controlled pullback touched EMA9/EMA20 zone and held EMA50")
    elif pullback_distance_atr <= 1.0:
        score += 15
        reasons.append("Pullback held EMA50 within 1 ATR of EMA20")
    else:
        score += 10
        reasons.append("Deeper pullback held EMA50")
    if 54 <= rsi_value <= 68:
        score += 10
    elif 50 <= rsi_value <= 72:
        score += 7
    elif 72 < rsi_value <= 75:
        score += 4
    reasons.append(f"RSI recovery momentum {rsi_value:.1f}")
    if above_vwap:
        score += 10
        reasons.append("Price recovered above session VWAP")
    if relative_volume_value >= 3.0:
        score += 15
        reasons.append(f"Recovery relative volume {relative_volume_value:.2f}x")
    elif relative_volume_value >= 2.0:
        score += 12
        reasons.append(f"Recovery relative volume {relative_volume_value:.2f}x")
    if recovery_extension_atr <= 0.5:
        score += 15
    elif recovery_extension_atr <= 1.0:
        score += 10
    else:
        score += 5
    reasons.append(
        f"Bullish recovery candle closed {recovery_extension_atr:.2f} ATR above prior 5-minute high"
    )
    if average_turnover >= minimum_average_bar_turnover * 5:
        score += 5
        reasons.append(f"Average 5-minute turnover ₹{average_turnover:,.0f}")
    elif average_turnover >= minimum_average_bar_turnover:
        score += 3
        reasons.append(f"Average 5-minute turnover ₹{average_turnover:,.0f}")
    if 0.15 <= atr_percent <= 2.5:
        score += 5
    elif 0.10 <= atr_percent <= 3.5:
        score += 3
    return min(score, 100.0), tuple(reasons)


def generate_intraday_pullback_candidates(
    candles_5m_by_symbol: Mapping[str, Sequence[Candle]],
    candles_1m_by_symbol: Mapping[str, Sequence[Candle]],
    nifty50_daily: Sequence[Candle],
    nifty200_daily: Sequence[Candle],
    *,
    minimum_score: float = 70.0,
    minimum_reward_risk: float = 1.5,
    relative_volume_min: float = 2.0,
    minimum_average_bar_turnover: float = 1_000_000.0,
    entry_cutoff_time: time | None = None,
    pullback_lookback_bars: int = 4,
    confirmation_window_minutes: int = 3,
    params: PullbackParams | None = None,
    feature_cache: MutableMapping[str, tuple] | None = None,
    scan_last_bars: int | None = None,
) -> tuple[TradeCandidate, ...]:
    """Generate pullback-confirmed intraday long candidates.

    A candidate requires a rising EMA9/20/50 trend, a controlled pullback into
    the EMA9/20 zone while holding EMA50, then a bullish 5-minute recovery bar
    closing above the preceding 5-minute high. A completed 1-minute candle must
    subsequently close above both the signal close and the immediately prior
    1-minute high; entry is the following 1-minute bar open.

    All features are computed on completed bars and all checks are causal.
    These are research rules, not evidence of profitability.
    """
    if params is None:
        # Legacy keyword arguments map onto the parameter object unchanged.
        params = PullbackParams(
            lookback_bars=pullback_lookback_bars,
            confirmation_window_minutes=confirmation_window_minutes,
            rel_volume_min=relative_volume_min, min_turnover=minimum_average_bar_turnover,
            min_score=minimum_score, min_reward_risk=minimum_reward_risk,
            cooldown_bars=pullback_lookback_bars, entry_cutoff=entry_cutoff_time,
        )
    pullback_lookback_bars = params.lookback_bars
    minimum_score = params.min_score
    minimum_reward_risk = params.min_reward_risk
    relative_volume_min = params.rel_volume_min
    minimum_average_bar_turnover = params.min_turnover
    entry_cutoff_time = params.entry_cutoff
    confirmation_window_minutes = params.confirmation_window_minutes

    result: list[TradeCandidate] = []
    for symbol, raw_five in candles_5m_by_symbol.items():
        five = tuple(raw_five)
        one = tuple(candles_1m_by_symbol.get(symbol, ()))
        if len(five) < 55 or len(one) < 3:
            continue
        if feature_cache is not None and symbol in feature_cache:
            features, tod_volume = feature_cache[symbol]
        else:
            features, tod_volume = prepare_symbol_features(five)
            if feature_cache is not None:
                feature_cache[symbol] = (features, tod_volume)
        last_emitted_signal_index = -10_000
        one_by_day: dict[object, list[int]] = {}
        for index, candle in enumerate(one):
            one_by_day.setdefault(local_date(candle.start_time), []).append(index)

        first_index = 50 if scan_last_bars is None else max(50, len(five) - scan_last_bars)
        for i in range(first_index, len(five)):
            # Avoid multiple alerts from the same short pullback/recovery sequence.
            if i - last_emitted_signal_index <= params.cooldown_bars:
                continue
            candle = five[i]
            feat = features[i]
            previous_feat = features[i - params.ema50_rising_bars]
            required = (
                feat.ema_9, feat.ema_20, feat.ema_50, feat.rsi_14,
                feat.atr_14, feat.atr_percent, feat.vwap,
                feat.relative_volume_20,
                previous_feat.ema_50,
            )
            if any(value is None for value in required):
                continue

            ema9 = float(feat.ema_9)
            ema20 = float(feat.ema_20)
            ema50 = float(feat.ema_50)
            atr_value = float(feat.atr_14)
            rsi_value = float(feat.rsi_14)
            rel_volume = float(feat.relative_volume_20)

            trend = (
                ema9 > ema20 > ema50
                and candle.close > ema50
                and ema50 > float(previous_feat.ema_50)
            )
            pullback_match = _recent_controlled_pullback(
                five, features, i, lookback_bars=pullback_lookback_bars,
                max_depth_atr=params.max_depth_atr,
                max_above_zone_atr=params.max_above_zone_atr,
            )
            pullback_ok = pullback_match is not None
            prior_high = five[i - 1].high
            recovery_extension_atr = (candle.close - prior_high) / atr_value
            recovery = (
                candle.close > candle.open
                and candle.close > prior_high
                and candle.close > ema9
                and candle.close > ema20
                and candle.close <= ema20 + params.max_extension_ema20_atr * atr_value
                and recovery_extension_atr >= params.min_recovery_close_above_prior_high_atr
            )
            momentum_ok = params.rsi_min <= rsi_value <= params.rsi_max
            vwap_ok = candle.close > float(feat.vwap)
            volume_ok = rel_volume >= relative_volume_min and (
                params.rel_volume_max is None or rel_volume < params.rel_volume_max
            )
            tod_value = tod_volume[i]
            if params.tod_rel_volume_min is not None:
                volume_ok = volume_ok and tod_value is not None and tod_value >= params.tod_rel_volume_min
            bar_minutes = minutes_from_open(candle)
            average_turnover = sum(
                five[j].close * five[j].volume
                for j in range(max(0, i - 20), i)
            ) / min(i, 20)

            if pullback_match is not None:
                pullback_feature = features[pullback_match[0]]
                # Signed: positive = low is below EMA20; negative = pullback low stayed
                # above EMA20 (a *shallower* pullback, which must not be scored as deep).
                pullback_distance_atr = (
                    (float(pullback_feature.ema_20) - pullback_match[1])
                    / float(pullback_feature.atr_14)
                )
            else:
                pullback_distance_atr = float("inf")
            score, reasons = _pullback_score(
                trend=trend,
                pullback_distance_atr=pullback_distance_atr,
                rsi_value=rsi_value,
                above_vwap=vwap_ok,
                relative_volume_value=rel_volume,
                recovery_extension_atr=recovery_extension_atr,
                average_turnover=average_turnover,
                minimum_average_bar_turnover=minimum_average_bar_turnover,
                atr_percent=float(feat.atr_percent),
            )
            if not (
                trend and pullback_ok and recovery and momentum_ok
                and vwap_ok and volume_ok
                and average_turnover >= minimum_average_bar_turnover
                and params.atr_pct_min <= float(feat.atr_percent) <= params.atr_pct_max
                and score >= minimum_score
            ):
                continue

            regime = regime_as_of(
                candle.end_time, nifty50_daily, nifty200_daily,
                include_same_date=False,
            )
            if not regime.allow_new_long_entries or regime.regime.value not in params.allowed_regimes:
                continue

            day_indices = one_by_day.get(local_date(candle.end_time), [])
            first_eligible_position = next(
                (position for position, index in enumerate(day_indices)
                 if one[index].start_time >= candle.end_time),
                None,
            )
            if first_eligible_position is None:
                continue

            confirmation_index: int | None = None
            entry_index: int | None = None
            last_position = min(
                len(day_indices) - 2,
                first_eligible_position + confirmation_window_minutes - 1,
            )
            for position in range(first_eligible_position, last_position + 1):
                one_index = day_indices[position]
                previous_one_index = one_index - 1
                if previous_one_index < 0:
                    continue
                previous_one = one[previous_one_index]
                confirm = one[one_index]
                next_bar = one[day_indices[position + 1]]
                if (
                    previous_one.end_time == confirm.start_time
                    and confirm.end_time == next_bar.start_time
                    and local_date(previous_one.start_time) == local_date(confirm.start_time)
                    and confirm.close > confirm.open
                    and confirm.close > candle.close
                    and confirm.close > previous_one.high
                ):
                    confirmation_index = one_index
                    entry_index = day_indices[position + 1]
                    break
            if confirmation_index is None or entry_index is None:
                continue

            entry_bar = one[entry_index]
            if entry_cutoff_time is not None:
                local_entry = entry_bar.start_time.astimezone(INDIA_TZ).time().replace(tzinfo=None)
                if local_entry >= entry_cutoff_time:
                    continue
            if params.earliest_entry is not None:
                local_entry_time = entry_bar.start_time.astimezone(INDIA_TZ).time().replace(tzinfo=None)
                if local_entry_time < params.earliest_entry:
                    continue

            entry = float(entry_bar.open)
            assert pullback_match is not None
            pullback_low = pullback_match[1]
            structural_stop = pullback_low - params.structure_buffer_atr * atr_value
            volatility_stop = entry - params.stop_atr_multiple * atr_value
            # Keep the stop below the pullback low and avoid an unrealistically
            # tight stop. The lower of the two levels is intentionally used.
            stop = min(structural_stop, volatility_stop)
            if not 0 < stop < entry:
                continue
            target, rr = safe_ratio_reward(entry, stop, minimum_reward_risk)
            if rr < minimum_reward_risk:
                continue
            stop_distance_bps = (entry - stop) / entry * 10_000.0
            cost_r = params.assumed_round_trip_cost_bps / stop_distance_bps
            if params.max_cost_r is not None and cost_r > params.max_cost_r:
                continue

            result.append(
                TradeCandidate(
                    strategy="intraday",
                    symbol=symbol,
                    signal_time=candle.end_time,
                    confirmation_time=one[confirmation_index].end_time,
                    entry_time=entry_bar.start_time,
                    reference_price=entry,
                    stop_price=stop,
                    target_price=target,
                    score=score,
                    risk_reward=rr,
                    regime=regime.regime.value,
                    risk_multiplier=regime.risk_multiplier,
                    reasons=reasons + (
                        f"Pullback depth {pullback_distance_atr:.2f} ATR from EMA20",
                        "Confirmed by 1-minute close above prior 1-minute high",
                    ),
                    atr_value=atr_value,
                    setup_variant="pullback_momentum",
                    features={
                        "rsi": rsi_value, "rel_volume": rel_volume,
                        "tod_rel_volume": float(tod_value) if tod_value is not None else float("nan"),
                        "pullback_depth_atr": pullback_distance_atr,
                        "recovery_extension_atr": recovery_extension_atr,
                        "ema20_extension_atr": (candle.close - ema20) / atr_value,
                        "atr_pct": float(feat.atr_percent),
                        "turnover": average_turnover,
                        "minutes_from_open": bar_minutes,
                        "vwap_distance_atr": (candle.close - float(feat.vwap)) / atr_value,
                        "trend_strength_atr": (ema9 - ema50) / atr_value,
                        "ema50_slope_atr": (ema50 - float(previous_feat.ema_50)) / atr_value,
                        "pullback_bars_ago": float(i - pullback_match[0]),
                        "entry_gap_atr": (entry - candle.close) / atr_value,
                        "stop_distance_bps": stop_distance_bps,
                        "cost_r_est": cost_r,
                    },
                )
            )
            last_emitted_signal_index = i
    return tuple(result)
