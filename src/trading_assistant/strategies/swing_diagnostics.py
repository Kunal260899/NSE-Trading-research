"""Stage-by-stage funnel for the swing strategy: where do candidates disappear?

A zero-trade backtest is a symptom. This reports, for every stage of
`generate_swing_candidates`, how many (symbol, day) rows survive, plus data
coverage problems (short history, missing relative strength, no hourly bars on
the confirmation session, regime blocking). The final count is asserted in
tests to equal the real generator's output so the two cannot silently drift.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time

from trading_assistant.features import compute_features
from trading_assistant.market.models import Candle
from trading_assistant.strategies.common import INDIA_TZ, local_date, regime_as_of, safe_ratio_reward
from trading_assistant.strategies.swing import _swing_score

STAGES = (
    "rows_evaluated", "features_available", "regime_allows_longs", "trend_ema_stack",
    "pullback_within_1_5_atr", "rsi_50_70", "relative_strength_positive", "relative_volume_ok",
    "score_at_least_min", "next_session_hourly_bars", "hourly_confirmation", "valid_stop_and_target",
)


def swing_funnel(
    daily_by_symbol: Mapping[str, Sequence[Candle]], hourly_by_symbol: Mapping[str, Sequence[Candle]],
    nifty50_daily: Sequence[Candle], nifty200_daily: Sequence[Candle], *,
    start_date: date | None = None, end_date: date | None = None, minimum_score: float = 70.0,
    minimum_reward_risk: float = 2.0, relative_volume_min: float = 1.2,
    record_from_stage: str = "relative_volume_ok", include_latest: bool = False,
) -> dict:
    """Funnel counts plus `rows`: one record per (symbol, signal day) that reached `record_from_stage`.

    include_latest=True also evaluates the newest daily bar (whose confirmation session has not
    happened yet) through the daily-signal stages: that is the swing *watchlist* for the next session.
    """
    rows: list[dict] = []
    stages: Counter[str] = Counter()
    data_issues: Counter[str] = Counter()
    regimes: Counter[str] = Counter()
    for symbol, raw_daily in daily_by_symbol.items():
        daily = tuple(raw_daily)
        hourly = tuple(hourly_by_symbol.get(symbol, ()))
        if len(daily) < 220:
            data_issues["symbols_with_under_220_daily_bars"] += 1
            continue
        if len(hourly) < 3:
            data_issues["symbols_with_under_3_hourly_bars"] += 1
            continue
        feats = compute_features(daily, benchmark_candles=nifty200_daily)
        hourly_by_date: dict[object, list[int]] = {}
        for idx, c in enumerate(hourly):
            hourly_by_date.setdefault(local_date(c.start_time), []).append(idx)
        last_bar = len(daily) if include_latest else len(daily) - 1
        for i in range(200, last_bar):
            candle, feat = daily[i], feats[i]
            session_date = local_date(candle.start_time)
            if (start_date and session_date < start_date) or (end_date and session_date > end_date):
                continue
            stages["rows_evaluated"] += 1
            if feat.relative_strength_20 is None:
                data_issues["rows_missing_relative_strength"] += 1
            needed = (feat.ema_20, feat.ema_50, feat.ema_200, feat.rsi_14, feat.atr_14, feat.atr_percent,
                      feat.relative_volume_20, feat.relative_strength_20)
            if any(v is None for v in needed):
                continue
            stages["features_available"] += 1
            signal_at = datetime.combine(session_date, time(15, 30), tzinfo=INDIA_TZ)
            regime = regime_as_of(signal_at, nifty50_daily, nifty200_daily, include_same_date=True)
            regimes[regime.regime.value] += 1
            if not regime.allow_new_long_entries:
                continue
            stages["regime_allows_longs"] += 1
            close, e20, e50, e200, atr_v = candle.close, feat.ema_20, feat.ema_50, feat.ema_200, feat.atr_14
            if not close > e20 > e50 > e200:
                continue
            stages["trend_ema_stack"] += 1
            if min(abs(close - e20), abs(close - e50)) > 1.5 * atr_v:
                continue
            stages["pullback_within_1_5_atr"] += 1
            if not 50 <= feat.rsi_14 <= 70:
                continue
            stages["rsi_50_70"] += 1
            if not feat.relative_strength_20 > 0:
                continue
            stages["relative_strength_positive"] += 1
            if feat.relative_volume_20 < relative_volume_min:
                continue
            stages["relative_volume_ok"] += 1
            row = {"symbol": symbol, "signal_date": session_date.isoformat(), "close": round(close, 2),
                   "ema20": round(e20, 2), "ema50": round(e50, 2), "ema200": round(e200, 2),
                   "rsi14": round(feat.rsi_14, 1), "rel_strength_20": round(feat.relative_strength_20, 4),
                   "rel_volume": round(feat.relative_volume_20, 2), "atr14": round(atr_v, 2),
                   "regime": regime.regime.value, "stage_reached": "relative_volume_ok"}
            rows.append(row)
            score, _ = _swing_score(
                close=close, ema20=e20, ema50=e50, ema200=e200, rsi_value=feat.rsi_14,
                relative_strength=feat.relative_strength_20, relative_volume=feat.relative_volume_20,
                atr_percent=feat.atr_percent, regime=regime.regime.value, atr_value=atr_v)
            if score < minimum_score:
                continue
            stages["score_at_least_min"] += 1
            row["score"] = round(score, 1)
            row["stage_reached"] = "score_at_least_min"
            if i + 1 >= len(daily):
                row["stage_reached"] = "WATCHLIST (awaiting next-session hourly confirmation)"
                continue
            next_date = local_date(daily[i + 1].start_time)
            day_idx = hourly_by_date.get(next_date, [])
            if len(day_idx) < 2:
                data_issues["signals_without_next_session_hourly_bars"] += 1
                continue
            stages["next_session_hourly_bars"] += 1
            row["stage_reached"] = "next_session_hourly_bars"
            confirm = hourly[day_idx[0]]
            if not (confirm.close > candle.close and confirm.close > confirm.open):
                continue
            stages["hourly_confirmation"] += 1
            row["stage_reached"] = "hourly_confirmation"
            entry = hourly[day_idx[1]].open
            stop = max(min(daily[j].low for j in range(max(0, i - 4), i + 1)), entry - 2.0 * atr_v)
            if not 0 < stop < entry:
                continue
            _, rr = safe_ratio_reward(entry, stop, minimum_reward_risk)
            if rr < minimum_reward_risk:
                continue
            stages["valid_stop_and_target"] += 1
            row.update({"stage_reached": "PICK (valid_stop_and_target)", "entry_est": round(entry, 2),
                        "stop": round(stop, 2), "target": round(entry + (entry - stop) * minimum_reward_risk, 2),
                        "risk_pct": round((entry - stop) / entry * 100, 2)})
    ordered = [{"stage": s, "survivors": stages.get(s, 0)} for s in STAGES]
    first_zero = next((row["stage"] for row in ordered if row["survivors"] == 0), None)
    return {"rows": rows, "funnel": ordered, "first_stage_with_zero_survivors": first_zero,
            "data_issues": dict(data_issues), "regime_days_seen": dict(regimes)}
