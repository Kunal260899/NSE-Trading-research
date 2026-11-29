from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from datetime import datetime, time

from trading_assistant.features import compute_features
from trading_assistant.market.models import Candle
from trading_assistant.strategies.common import INDIA_TZ, local_date, regime_as_of, safe_ratio_reward
from trading_assistant.strategies.models import TradeCandidate


def _swing_score(
    *, close: float, ema20: float, ema50: float, ema200: float,
    rsi_value: float, relative_strength: float, relative_volume: float,
    atr_percent: float, regime: str, atr_value: float,
) -> tuple[float, tuple[str, ...]]:
    points = 0.0
    reasons: list[str] = []
    if close > ema20 > ema50 > ema200:
        pullback_near = min(abs(close - ema20), abs(close - ema50)) <= 1.5 * atr_value
        points += 25 if pullback_near else 20
        reasons.append("Daily trend aligned above EMA 20/50/200")
        if pullback_near:
            reasons.append("Price is within 1.5 ATR of EMA 20 or EMA 50")
    if 50 <= rsi_value <= 70:
        points += 20 if 54 <= rsi_value <= 66 else 15
        reasons.append(f"RSI momentum {rsi_value:.1f}")
    if relative_strength > 0:
        points += 20 if relative_strength >= 0.03 else 15
        reasons.append(f"Outperforming Nifty 200 by {relative_strength * 100:.2f}% over 20 sessions")
    if relative_volume >= 1.5:
        points += 15
        reasons.append(f"Daily relative volume {relative_volume:.2f}x")
    elif relative_volume >= 1.2:
        points += 11
        reasons.append(f"Daily relative volume {relative_volume:.2f}x")
    if 0.5 <= atr_percent <= 5.0:
        points += 10
    elif 0.25 <= atr_percent <= 7.0:
        points += 6
    if regime == "bullish":
        points += 10
        reasons.append("Nifty 50 and Nifty 200 bullish market regime")
    elif regime == "neutral":
        points += 5
        reasons.append("Neutral market regime: reduced risk")
    return min(points, 100.0), tuple(reasons)


@dataclass(frozen=True, slots=True)
class SwingParams:
    """Every tunable swing rule. Defaults reproduce the original strategy exactly."""

    min_score: float = 70.0
    target_r: float = 2.0
    rel_volume_min: float = 1.2
    rsi_min: float = 50.0
    rsi_max: float = 70.0
    pullback_atr: float = 1.5               # close within this many ATR of EMA20 or EMA50
    rs_min: float = 0.0                     # 20-session outperformance vs Nifty 200
    stop_mode: str = "tighter"              # "tighter" = max(structure, ATR stop) (original); "wider" = min
    stop_atr_multiple: float = 2.0
    structure_lookback: int = 5
    min_stop_pct: float | None = None       # widen stops tighter than this (they got whipsawed)
    max_stop_pct: float | None = None       # skip setups whose stop is wider than this
    max_ema20_extension_atr: float | None = None   # skip overextended entries
    allowed_regimes: tuple[str, ...] = ("bullish", "neutral")

    def __post_init__(self) -> None:
        if self.stop_mode not in {"tighter", "wider"}:
            raise ValueError("stop_mode must be 'tighter' or 'wider'")
        if self.target_r <= 0 or self.stop_atr_multiple <= 0 or self.pullback_atr <= 0:
            raise ValueError("target_r, stop_atr_multiple and pullback_atr must be positive")
        if self.rsi_min >= self.rsi_max or self.structure_lookback < 1:
            raise ValueError("invalid RSI range or structure lookback")
        if self.min_stop_pct is not None and self.max_stop_pct is not None and self.min_stop_pct >= self.max_stop_pct:
            raise ValueError("min_stop_pct must be below max_stop_pct")


def generate_swing_candidates(
    daily_by_symbol: Mapping[str, Sequence[Candle]],
    hourly_by_symbol: Mapping[str, Sequence[Candle]],
    nifty50_daily: Sequence[Candle],
    nifty200_daily: Sequence[Candle],
    *,
    minimum_score: float = 70.0,
    minimum_reward_risk: float = 2.0,
    relative_volume_min: float = 1.2,
    params: SwingParams | None = None,
    feature_cache: MutableMapping[str, tuple] | None = None,
) -> tuple[TradeCandidate, ...]:
    """Create daily trend/pullback candidates with next-session hourly confirmation."""
    if params is None:
        params = SwingParams(min_score=minimum_score, target_r=minimum_reward_risk,
                             rel_volume_min=relative_volume_min)
    minimum_score, minimum_reward_risk = params.min_score, params.target_r
    relative_volume_min = params.rel_volume_min
    result: list[TradeCandidate] = []
    for symbol, raw_daily in daily_by_symbol.items():
        daily = tuple(raw_daily)
        hourly = tuple(hourly_by_symbol.get(symbol, ()))
        if len(daily) < 220 or len(hourly) < 3:
            continue
        if feature_cache is not None and symbol in feature_cache:
            features = feature_cache[symbol]
        else:
            features = compute_features(daily, benchmark_candles=nifty200_daily)
            if feature_cache is not None:
                feature_cache[symbol] = features
        hourly_by_date: dict[object, list[int]] = {}
        for index, candle in enumerate(hourly):
            hourly_by_date.setdefault(local_date(candle.start_time), []).append(index)
        for i in range(200, len(daily) - 1):
            candle = daily[i]
            feat = features[i]
            values = (
                feat.ema_20, feat.ema_50, feat.ema_200, feat.rsi_14,
                feat.atr_14, feat.atr_percent, feat.relative_volume_20,
                feat.relative_strength_20,
            )
            if any(value is None for value in values):
                continue
            session_date = local_date(candle.start_time)
            signal_at = datetime.combine(session_date, time(15, 30), tzinfo=INDIA_TZ)
            regime = regime_as_of(
                signal_at, nifty50_daily, nifty200_daily, include_same_date=True
            )
            if not regime.allow_new_long_entries or regime.regime.value not in params.allowed_regimes:
                continue
            trend_ok = candle.close > float(feat.ema_20) > float(feat.ema_50) > float(feat.ema_200)
            pullback_ok = min(
                abs(candle.close - float(feat.ema_20)),
                abs(candle.close - float(feat.ema_50)),
            ) <= params.pullback_atr * float(feat.atr_14)
            momentum_ok = params.rsi_min <= float(feat.rsi_14) <= params.rsi_max
            strength_ok = float(feat.relative_strength_20) > params.rs_min
            ext_atr = (candle.close - float(feat.ema_20)) / float(feat.atr_14)
            if params.max_ema20_extension_atr is not None and ext_atr > params.max_ema20_extension_atr:
                continue
            volume_ok = float(feat.relative_volume_20) >= relative_volume_min
            if not (trend_ok and pullback_ok and momentum_ok and strength_ok and volume_ok):
                continue
            score, reasons = _swing_score(
                close=candle.close, ema20=float(feat.ema_20), ema50=float(feat.ema_50),
                ema200=float(feat.ema_200), rsi_value=float(feat.rsi_14),
                relative_strength=float(feat.relative_strength_20),
                relative_volume=float(feat.relative_volume_20),
                atr_percent=float(feat.atr_percent), regime=regime.regime.value,
                atr_value=float(feat.atr_14),
            )
            if score < minimum_score:
                continue
            # The first complete 60-minute candle on the next session confirms;
            # entry is the following hourly bar's open, never the confirm bar's open.
            # Use the immediately following trading session from this stock's
            # daily history. Do not silently jump to a later date when hourly
            # data is missing, because that would create a false late entry.
            next_session_date = local_date(daily[i + 1].start_time)
            day_indices = hourly_by_date.get(next_session_date, [])
            if len(day_indices) < 2:
                continue
            confirmation_index = day_indices[0]
            confirmation = hourly[confirmation_index]
            if not (confirmation.close > candle.close and confirmation.close > confirmation.open):
                continue
            entry_index = day_indices[1]
            entry_bar = hourly[entry_index]
            entry = entry_bar.open
            recent_lows = [daily[j].low for j in range(max(0, i - params.structure_lookback + 1), i + 1)]
            structure_stop = min(recent_lows)
            atr_stop = entry - params.stop_atr_multiple * float(feat.atr_14)
            stop = max(structure_stop, atr_stop) if params.stop_mode == "tighter" else min(structure_stop, atr_stop)
            if params.min_stop_pct is not None and (entry - stop) / entry * 100 < params.min_stop_pct:
                stop = entry * (1 - params.min_stop_pct / 100)
            if not 0 < stop < entry:
                continue
            stop_pct = (entry - stop) / entry * 100
            if params.max_stop_pct is not None and stop_pct > params.max_stop_pct:
                continue
            target, rr = safe_ratio_reward(entry, stop, minimum_reward_risk)
            if rr < minimum_reward_risk:
                continue
            result.append(
                TradeCandidate(
                    strategy="swing", symbol=symbol,
                    signal_time=signal_at,
                    confirmation_time=confirmation.end_time,
                    entry_time=entry_bar.start_time,
                    reference_price=entry, stop_price=stop, target_price=target,
                    score=score, risk_reward=rr, regime=regime.regime.value,
                    risk_multiplier=regime.risk_multiplier,
                    reasons=reasons + ("Confirmed by completed next-session 60-minute candle",),
                    atr_value=float(feat.atr_14),
                    setup_variant="swing_trend_pullback",
                    features={
                        "rsi": float(feat.rsi_14), "rel_volume": float(feat.relative_volume_20),
                        "rel_strength_20": float(feat.relative_strength_20), "atr_pct": float(feat.atr_percent),
                        "stop_pct": stop_pct, "ema20_extension_atr": ext_atr,
                        "trend_gap_atr": (float(feat.ema_20) - float(feat.ema_200)) / float(feat.atr_14),
                    },
                )
            )
    return tuple(result)
